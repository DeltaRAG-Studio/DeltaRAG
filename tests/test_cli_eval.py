"""CLI version follows the service, and eval writes a receipt."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from deltarag import __version__
from deltarag.cli.main import main
from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.providers.factory import create_embedder


def _json(capsys, code: int) -> dict:
    out, err = capsys.readouterr()
    assert code == 0, err
    return json.loads(out)


def _corpus(root: Path) -> tuple[Path, Path]:
    corpus = root / "corpus"
    files = corpus / "files"
    files.mkdir(parents=True)
    (files / "spec.v1.md").write_text("# Spec\n\nThe pagination limit is 100.\n", encoding="utf-8")
    (files / "spec.v2.md").write_text("# Spec\n\nThe pagination limit is 200.\n", encoding="utf-8")
    (corpus / "manifest.json").write_text(json.dumps({
        "documents": [{
            "external_id": "spec.md",
            "versions": [
                {"path": "files/spec.v1.md", "valid_from": "2024-01-01T00:00:00+00:00"},
                {"path": "files/spec.v2.md", "valid_from": "2024-06-01T00:00:00+00:00"},
            ],
        }],
    }), encoding="utf-8")
    questions = root / "questions.jsonl"
    questions.write_text(json.dumps({
        "id": "q1",
        "query": "pagination limit",
        "relevant": [{"external_id": "spec.md", "version": 2}],
    }) + "\n", encoding="utf-8")
    return corpus, questions


def _prepare(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "mock")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "none")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    monkeypatch.delenv("DELTARAG_EVAL_UPLOAD", raising=False)


def test_version_json_uses_the_package_version(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    report = _json(capsys, main(["version", "--json"]))
    assert report["version"] == __version__
    assert report["python"]
    assert report["storage_backend"]
    monkeypatch.setattr(
        "deltarag.cli.main._remote_health",
        lambda _host: {"status": "ok", "version": "9.9.0"},
    )
    remote = _json(capsys, main(["--host", "https://app.deltarag.org", "--json", "version"]))
    assert remote["version"] == __version__
    assert remote["server_version"] == "9.9.0"
    assert remote["compatible"] is False


def test_local_eval_is_deterministic_and_names_an_external_model(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    corpus, questions = _corpus(tmp_path)
    first = _json(capsys, main([
        "--json", "eval", str(corpus), str(questions), "--output", "one.json",
    ]))
    second = _json(capsys, main([
        "--json", "eval", str(corpus), str(questions), "--output", "two.json",
    ]))
    assert first["schema_version"] == 1
    assert first["package_version"] == __version__
    assert first["server_version"] == __version__
    assert first["limits"]["deterministic"] is True
    assert first["environment"]["same_engine"] is True
    assert first["metrics"] == second["metrics"]
    stable = ("id", "hit", "version", "section_path", "page")
    assert [{key: item[key] for key in stable} for item in first["evidence"]] == [
        {key: item[key] for key in stable} for item in second["evidence"]
    ]
    assert first["run_id"] == second["run_id"]
    assert json.loads(Path("one.json").read_text(encoding="utf-8"))["corpus_sha256"]

    def fake_embedder(cfg, key_pool=None, *, allow_local=True):
        cloned = cfg.model_copy(update={"provider": "mock"})
        return create_embedder(cloned, key_pool, allow_local=allow_local)

    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "openai_compat")
    monkeypatch.setenv("DELTARAG_EMBED_MODEL", "text-embedding-3-small")
    monkeypatch.setattr("deltarag.engine.service.create_embedder", fake_embedder)
    external = _json(capsys, main([
        "--json", "eval", str(corpus), str(questions), "--output", "external.json",
    ]))
    assert external["limits"]["deterministic"] is False
    assert external["embedding"]["model"] == "text-embedding-3-small"
    assert external["embedding"]["provider"] == "openai_compat"


def test_eval_refuses_the_user_home(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    corpus, questions = _corpus(tmp_path)
    assert main(["kb", "create", "notes"]) == 0
    capsys.readouterr()
    note = tmp_path / "note.md"
    note.write_text("keep me\n", encoding="utf-8")
    assert main(["doc", "add", str(note), "--kb", "notes"]) == 0
    capsys.readouterr()
    code = main(["eval", str(corpus), str(questions), "--keep-home", str(tmp_path / "home")])
    assert code == 1
    assert "DeltaRAG home" in capsys.readouterr().err
    database = sqlite3.connect(tmp_path / "home" / "deltarag.db")
    row = database.execute(
        "SELECT current_version FROM doc_lineages WHERE external_id = ?",
        ("note.md",),
    ).fetchone()
    database.close()
    assert row == (1,)


def test_remote_eval_confirms_upload_and_records_the_server_version(tmp_path, monkeypatch, capsys):
    _prepare(monkeypatch, tmp_path)
    corpus, questions = _corpus(tmp_path)
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "remote.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    host = "http://127.0.0.1:9"
    versions = {"value": __version__}
    with TestClient(create_app(DeltaRAGService(cfg))) as client:
        registered = client.post("/api/v1/auth/register", json={
            "email": "eval@example.test", "username": "eval", "password": "password123",
            "accept_terms": True, "terms_version": "2026-12-06",
        })
        assert registered.is_success, registered.text
        account = registered.json()
        auth = {"Authorization": f"Bearer {account['token']}"}
        home = account["user"]["home_tenant_id"]
        minted = client.post(
            f"/api/v1/workspaces/{home}/api-keys", headers=auth,
            json={"name": "eval", "scopes": ["docs:read", "search:read", "ingest:write"]},
        )
        assert minted.is_success, minted.text
        calls = {"n": 0}

        def send(_host, key, method, path, body, params):
            calls["n"] += 1
            if path == "/api/v1/system/health":
                payload = client.get(path).json()
                payload["version"] = versions["value"]
                return 200, payload
            response = client.request(
                method, path, headers={"Authorization": f"Bearer {key}"}, json=body, params=params,
            )
            try:
                payload = response.json()
            except ValueError:
                payload = {"detail": response.text}
            return response.status_code, payload

        monkeypatch.setattr("deltarag.cli.remote._send", send)
        monkeypatch.setattr(
            "deltarag.cli.main._remote_health",
            lambda _host: {"status": "ok", "version": __version__},
        )
        assert main(["--host", host, "login", "--api-key", minted.json()["plaintext"]]) == 0
        capsys.readouterr()
        calls["n"] = 0
        assert main(["--host", host, "eval", str(corpus), str(questions)]) == 1
        assert calls["n"] == 0
        capsys.readouterr()

        monkeypatch.setenv("DELTARAG_EVAL_UPLOAD", "1")
        kept = _json(capsys, main([
            "--host", host, "--json", "eval", str(corpus), str(questions),
            "--keep-collection", "evalkeep", "--output", "remote.json",
        ]))
        assert kept["server_version"] == __version__
        assert kept["environment"]["same_engine"] is True
        listed = client.get(
            "/api/v1/tools/documents",
            headers={"Authorization": f"Bearer {minted.json()['plaintext']}"},
            params={"collection": "evalkeep"},
        )
        assert listed.status_code == 200
        assert listed.json()["documents"]

        versions["value"] = "9.9.9"
        other = _json(capsys, main([
            "--host", host, "--json", "eval", str(corpus), str(questions),
            "--keep-collection", "evalother", "--output", "other.json",
        ]))
        assert other["server_version"] == "9.9.9"
        assert other["environment"]["same_engine"] is False
        assert other["run_id"] != kept["run_id"]
