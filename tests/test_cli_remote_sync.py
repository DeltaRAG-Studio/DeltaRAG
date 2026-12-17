"""Remote directory sync against the tools API, and a dead host leaves local data."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from deltarag.cli.main import main
from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "remote.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


def _json(capsys, code: int) -> dict:
    out, err = capsys.readouterr()
    assert code == 0, err
    return json.loads(out)


def _prepare(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "mock")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "none")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)


def test_remote_sync_is_idempotent_and_a_conflict_keeps_the_remote_text(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "deltarag.cli.main._remote_health",
        lambda _host: {"status": "ok", "version": "0.3.5"},
    )
    host = "http://127.0.0.1:9"
    with TestClient(create_app(_service(tmp_path))) as client:
        registered = client.post("/api/v1/auth/register", json={
            "email": "sync@example.test",
            "username": "syncer",
            "password": "password123",
            "accept_terms": True,
            "terms_version": "2026-12-06",
        })
        assert registered.is_success, registered.text
        account = registered.json()
        auth = {"Authorization": f"Bearer {account['token']}"}
        home = account["user"]["home_tenant_id"]
        minted = client.post(
            f"/api/v1/workspaces/{home}/api-keys",
            headers=auth,
            json={"name": "sync", "scopes": ["docs:read", "ingest:write", "docs:delete"]},
        )
        assert minted.is_success, minted.text
        key = minted.json()["plaintext"]

        def send(_host: str, api_key: str, method: str, path: str, body, params):
            response = client.request(
                method, path, headers={"Authorization": f"Bearer {api_key}"}, json=body, params=params,
            )
            try:
                payload = response.json()
            except ValueError:
                payload = {"detail": response.text}
            return response.status_code, payload

        monkeypatch.setattr("deltarag.cli.remote._send", send)
        assert main(["--host", host, "login", "--api-key", key]) == 0
        capsys.readouterr()
        vault = tmp_path / "vault"
        vault.mkdir()
        note = vault / "note.md"
        note.write_text("# Hello\n\nThe limit is 200.\n", encoding="utf-8")
        first = _json(capsys, main(["--host", host, "--json", "sync", str(vault), "--kb", "notes"]))
        assert first["updated"] == 1
        assert first["uploaded_bytes"] > 0
        assert note.read_text(encoding="utf-8").startswith("# Hello")
        second = _json(capsys, main(["--host", host, "--json", "sync", str(vault), "--kb", "notes"]))
        assert second["uploaded_bytes"] == 0
        assert second["skipped"] == 1
        listed = _json(capsys, main(["--host", host, "--json", "doc", "list", "--kb", "notes"]))
        assert listed["documents"][0]["external_id"] == "note.md"

        note.write_text("# Hello\n\nThe limit is 400.\n", encoding="utf-8")
        remote_text = "# Hello\n\nThe limit is 300.\n"
        changed = _json(capsys, main([
            "--host", host, "--json", "doc", "update", "note.md", "--kb", "notes", "--text", remote_text,
        ]))
        assert main(["--host", host, "sync", str(vault), "--kb", "notes"]) == 3
        assert "conflict" in capsys.readouterr().err
        fetched = _json(capsys, main(["--host", host, "--json", "doc", "get", "note.md", "--kb", "notes"]))
        assert "300" in fetched["content"]
        assert fetched["version"] == changed["version"]


def test_remote_search_reports_index_freshness():
    from argparse import Namespace

    from deltarag.cli.errors import CliError
    from deltarag.cli.remote import _search

    seen: dict = {}

    class Client:
        host = "https://app.deltarag.org"

        def call(self, method, path, *, body=None, params=None):
            seen["body"] = body
            return {
                "index_freshness": "partial_pending",
                "retrieval_health": {
                    "result_status": "ok",
                    "degradations": [{"code": "embedding_pending", "severity": "warning"}],
                },
                "results": [{
                    "external_id": "a.md",
                    "lineage_id": "lin",
                    "version": 2,
                    "section": "Intro",
                    "page": 1,
                    "text": "hello",
                    "score": 0.5,
                }],
            }

    args = Namespace(
        kb="notes", query="hello", top_k=5, version=0, lineage="lin",
        at_time="2020-01-01T00:00:00+00:00", as_known_at="",
    )
    payload = _search(Client(), args)
    assert seen["body"]["temporal_mode"] == "point_in_time"
    assert seen["body"]["lineage_ids"] == ["lin"]
    assert payload["index_freshness"] == "partial_pending"
    assert payload["degradations"] == ["embedding_pending"]
    assert payload["hits"][0]["section_path"] == "Intro"
    try:
        _search(Client(), Namespace(**{**args.__dict__, "version": 2}))
    except CliError as exc:
        assert exc.code == "invalid_argument"
    else:
        raise AssertionError("remote --version should name the clock flags")


def test_dead_remote_sync_does_not_change_the_local_version(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    home = tmp_path / "home"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("# Local\n\nStay.\n", encoding="utf-8")
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    added = _json(capsys, main(["--json", "doc", "add", str(vault / "note.md"), "--kb", "notes"]))
    monkeypatch.setattr(
        "deltarag.cli.main._remote_health",
        lambda _host: {"status": "ok", "version": "0.3.5"},
    )
    assert main(["--host", "http://127.0.0.1:1", "login", "--api-key", "dr_" + ("c" * 24)]) == 0
    capsys.readouterr()
    assert main(["--host", "http://127.0.0.1:1", "sync", str(vault), "--kb", "notes"]) == 6
    database = sqlite3.connect(home / "deltarag.db")
    version = database.execute(
        "SELECT current_version FROM doc_lineages WHERE external_id = ?", ("note.md",),
    ).fetchone()
    database.close()
    assert int(version[0]) == added["version"]
