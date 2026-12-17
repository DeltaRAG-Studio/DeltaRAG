"""Phase-1 CLI: contexts, offline whoami, and read-only doctor."""

from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from deltarag import __version__
from deltarag.cli.main import main
from deltarag.storage.migrations import LATEST_SCHEMA_VERSION


def _json(capsys, code: int) -> dict:
    assert code == 0
    out, err = capsys.readouterr()
    assert err == ""
    return json.loads(out)


def test_context_crud_and_guardrails(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    data = tmp_path / "box"
    data.mkdir()
    (data / "keep.txt").write_text("keep", encoding="utf-8")

    assert main(["context", "create", "local", "--home", str(data)]) == 3
    capsys.readouterr()
    created = _json(capsys, main(["--json", "context", "create", "box", "--home", str(data)]))
    assert created["context"]["kind"] == "local"
    assert main(["context", "create", "box", "--host", "https://example.test"]) == 3
    assert main(["context", "create", "team", "--home", str(data), "--host", "https://example.test"]) == 1
    capsys.readouterr()
    remote = _json(capsys, main(["context", "create", "team", "--host", "https://example.test/root/", "--json"]))
    assert remote["context"]["host"] == "https://example.test/root"
    assert main(["context", "use", "team"]) == 0
    capsys.readouterr()
    shown = _json(capsys, main(["context", "show", "--json"]))
    assert shown["context"]["name"] == "team" and shown["context"]["current"] is True
    assert main(["context", "delete", "team", "--delete-data", "--yes"]) == 1
    assert main(["context", "delete", "local"]) == 1
    assert main(["context", "delete", "missing"]) == 2
    assert main(["context", "delete", "team"]) == 0
    capsys.readouterr()
    current = _json(capsys, main(["context", "show", "--json"]))
    assert current["context"]["name"] == "local"

    assert main(["context", "delete", "box", "--delete-data"]) == 1
    assert (data / "keep.txt").is_file()
    assert main(["context", "delete", "box", "--delete-data", "--yes"]) == 0
    assert not data.exists()
    stored = (tmp_path / "contexts.json").read_text(encoding="utf-8")
    assert "keep.txt" not in stored

    root = tmp_path / "root-context"
    root.mkdir()
    assert main(["context", "create", "root", "--home", str(tmp_path)]) == 0
    capsys.readouterr()
    assert main(["context", "delete", "root", "--delete-data", "--yes"]) == 1
    assert (tmp_path / "contexts.json").is_file()


def test_version_flag_and_manual(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DELTARAG_EMBED_PROVIDER", "mock")
    monkeypatch.setenv("DELTARAG_RERANK_PROVIDER", "none")
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    assert main(["-v"]) == 0
    out, err = capsys.readouterr()
    assert err == ""
    assert out.strip() == __version__
    assert main(["-V", "--quiet"]) == 0
    assert capsys.readouterr().out == ""
    payload = _json(capsys, main(["--version", "--json"]))
    assert payload == {"ok": True, "version": __version__}

    assert main(["man"]) == 0
    manual = capsys.readouterr().out
    assert "deltarag -v" in manual
    assert "login" in manual
    assert main(["help", "login"]) == 0
    login_help = capsys.readouterr().out
    assert "--api-key" in login_help
    assert main(["man", "doc", "add"]) == 0
    assert "external-id" in capsys.readouterr().out
    assert main(["man", "missing"]) == 1
    assert "Unknown command missing" in capsys.readouterr().err
    assert main(["search", "pagination", "--version", "3"]) == 1
    assert "--version needs --lineage" in capsys.readouterr().err


def test_whoami_is_offline_and_remote_host_is_not_saved(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    payload = _json(capsys, main(["whoami", "--json"]))
    assert payload["kind"] == "local"
    assert payload["version"] == __version__
    assert payload["data_dir"] == str(tmp_path)
    assert "api_key" not in payload
    assert not (tmp_path / "contexts.json").exists()

    monkeypatch.setenv("DELTARAG_API_KEY", "dr_test_secret_value")
    assert main(["whoami", "--json"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: invalid_argument:")

    code = main(["--host", "http://127.0.0.1:1", "--json", "whoami"])
    out, err = capsys.readouterr()
    assert code == 6
    assert err.startswith("error: unavailable:")
    assert json.loads(out)["error"]["code"] == "unavailable"
    assert "dr_test_secret_value" not in out + err
    assert not (tmp_path / "contexts.json").exists()


def test_doctor_reads_schema_without_migrating(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    assert main(["doctor"]) == 1
    capsys.readouterr()

    database = tmp_path / "deltarag.db"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT, checksum TEXT, applied_at TEXT)"
    )
    connection.execute(
        "INSERT INTO schema_migrations VALUES (?, 'latest', 'x', 'now')", (LATEST_SCHEMA_VERSION,),
    )
    connection.commit()
    connection.close()
    report = _json(capsys, main(["doctor", "--json"]))
    assert report["schema_version"] == LATEST_SCHEMA_VERSION
    assert report["home_writable"] is True
    assert report["config_file"] == ""
    assert any("online backup" in item for item in report["warnings"])
    assert "secret" not in json.dumps(report)

    connection = sqlite3.connect(database)
    connection.execute("UPDATE schema_migrations SET version = ?", (LATEST_SCHEMA_VERSION + 1,))
    connection.commit()
    connection.close()
    assert main(["doctor", "--json"]) == 8
    out, err = capsys.readouterr()
    assert json.loads(out)["error"]["code"] == "incompatible"
    assert err.startswith("error: incompatible:")


def test_remote_context_refuses_serve_and_commands_have_exit_codes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)

    def refuse(**_kwargs):
        raise AssertionError("serve started")

    monkeypatch.setattr("deltarag.quickstart.serve_process", refuse)
    assert main(["context", "create", "team", "--host", "https://example.test"]) == 0
    capsys.readouterr()
    assert main(["context", "use", "team"]) == 0
    capsys.readouterr()
    assert main(["serve"]) == 1
    assert "remote" in capsys.readouterr().err
    assert main(["nope"]) == 1
    capsys.readouterr()
    version = _json(capsys, main(["version", "--json"]))
    assert version["version"] == __version__
    assert version["python"]
    assert version["storage_backend"]


def test_no_argument_still_starts_local_studio(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["deltarag"])
    called = {}
    monkeypatch.setattr(
        "deltarag.quickstart.serve_process", lambda **kwargs: called.setdefault("ran", kwargs),
    )
    from deltarag.quickstart import main as start

    start()
    assert called["ran"] == {}
    assert "deltarag serve" in capsys.readouterr().err


def test_version_command_does_not_start_studio(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["deltarag", "version", "--quiet"])

    def refuse(**_kwargs):
        raise AssertionError("serve started")

    monkeypatch.setattr("deltarag.quickstart.serve_process", refuse)
    from deltarag.quickstart import main as start

    with pytest.raises(SystemExit) as exc:
        start()
    assert exc.value.code == 0


def test_keychain_failure_writes_an_owner_only_file(tmp_path, monkeypatch):
    from deltarag.cli import credentials

    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.delenv("DELTARAG_CREDENTIAL_STORE", raising=False)

    class BrokenKeychain:
        def set_password(self, *_args):
            raise OSError("keychain unavailable")

    monkeypatch.setattr(credentials, "_keychain", lambda: BrokenKeychain())
    credentials.save_key("https://example.test", "dr_test")
    path = tmp_path / "credentials" / "keys.json"
    assert path.is_file()
    assert path.stat().st_mode & 0o777 == 0o600
    assert credentials.load_key("https://example.test") == "dr_test"
