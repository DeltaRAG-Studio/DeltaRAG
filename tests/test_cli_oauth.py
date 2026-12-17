"""CLI authorization code, PKCE, and remote document commands."""

from __future__ import annotations

import json
import os
import urllib.error
from pathlib import Path
from typing import Self
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient

from deltarag.cli.errors import CliError
from deltarag.cli.main import main
from deltarag.cli.oauth import pkce, require_matching_state
from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app


def _service(tmp_path: Path) -> DeltaRAGService:
    cfg = DeltaRAGConfig()
    cfg.storage.backend = "sqlite"
    cfg.storage.sqlite_path = str(tmp_path / "oauth.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.models.embedding.provider = "mock"
    cfg.models.reranker.provider = "none"
    cfg.server.host = "127.0.0.1"
    return DeltaRAGService(cfg)


def _register(client: TestClient, name: str) -> tuple[dict, dict[str, str]]:
    response = client.post("/api/v1/auth/register", json={
        "email": f"{name}@example.test",
        "username": name,
        "password": "password123",
        "accept_terms": True,
        "terms_version": "2026-12-06",
    })
    assert response.is_success, response.text
    account = response.json()
    return account["user"], {"Authorization": f"Bearer {account['token']}"}


def _json(capsys, code: int) -> dict:
    out, err = capsys.readouterr()
    assert code == 0, err
    return json.loads(out)


def test_token_exchange_names_the_cli(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.setenv("DELTARAG_CREDENTIAL_STORE", "file")
    captured: dict[str, str] = {}

    class _Body:
        def read(self) -> bytes:
            return b'{"access_token":"dr_example_key","workspace":"default"}'

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_exc) -> bool:
            return False

    def _open(request, timeout=30):
        del timeout
        captured["ua"] = request.get_header("User-agent")
        return _Body()

    monkeypatch.setattr("deltarag.cli.oauth.urllib.request.urlopen", _open)
    from deltarag.cli.oauth import exchange

    payload = exchange(
        "https://app.deltarag.org",
        code="c",
        verifier="v",
        redirect_uri="http://127.0.0.1:9/callback",
        state="s",
        expected_state="s",
    )
    assert captured["ua"].startswith("deltarag-cli/")
    assert payload["access_token"] == "dr_example_key"


def test_edge_block_is_named_in_the_login_error() -> None:
    from deltarag.cli.oauth import _refused

    class _Denied(urllib.error.HTTPError):
        def __init__(self) -> None:
            super().__init__(
                "https://app.deltarag.org/api/v1/oauth/cli/token",
                403,
                "Forbidden",
                hdrs=None,
                fp=None,
            )

        def read(self) -> bytes:
            return b"error code: 1010"

    message = _refused(_Denied())
    assert "edge" in message
    assert "refused the login code" not in message


def test_device_code_login_issues_one_key(tmp_path: Path) -> None:
    with TestClient(create_app(_service(tmp_path))) as client:
        _user, auth = _register(client, "device")
        started = client.post("/api/v1/oauth/cli/device", json={
            "client_id": "deltarag-cli",
            "scope": "docs:read,search:read",
        })
        assert started.status_code == 200, started.text
        body = started.json()
        pending = client.post("/api/v1/oauth/cli/token", json={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": "deltarag-cli",
            "device_code": body["device_code"],
        })
        assert pending.status_code == 400
        assert pending.json()["detail"] == "authorization_pending"
        page = client.get(
            "/api/v1/oauth/cli/device",
            params={"user_code": body["user_code"]},
            headers=auth,
        )
        assert page.status_code == 200
        assert "password" not in page.text.lower()
        approved = client.post(
            "/api/v1/oauth/cli/device/approve",
            data={"user_code": body["user_code"], "confirm": "yes"},
            headers=auth,
        )
        assert approved.status_code == 200, approved.text
        traded = client.post("/api/v1/oauth/cli/token", json={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": "deltarag-cli",
            "device_code": body["device_code"],
        })
        assert traded.status_code == 200, traded.text
        assert traded.json()["access_token"].startswith("dr_")
        again = client.post("/api/v1/oauth/cli/token", json={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": "deltarag-cli",
            "device_code": body["device_code"],
        })
        assert again.status_code == 400


def test_tampered_state_does_not_call_the_token_endpoint() -> None:
    with pytest.raises(CliError, match="state"):
        require_matching_state("expected", "tampered")


def test_pkce_consent_issues_one_key_and_rejects_a_bad_callback(tmp_path: Path) -> None:
    verifier, challenge = pkce()
    state = "state-1"
    redirect_uri = "http://127.0.0.1:9/callback"
    query = {
        "response_type": "code",
        "client_id": "deltarag-cli",
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    with TestClient(create_app(_service(tmp_path))) as client:
        _user, auth = _register(client, "owner")
        client.cookies.clear()
        anon = client.get("/api/v1/oauth/cli/authorize", params=query, follow_redirects=False)
        assert anon.status_code == 302
        assert anon.headers["location"].startswith("/login?next=")
        nxt = unquote(anon.headers["location"].split("next=", 1)[1])
        assert nxt.startswith("/api/v1/oauth/cli/authorize")
        assert "password" not in anon.headers["location"].lower()
        rejected = client.get("/api/v1/oauth/cli/authorize", params={
            **query, "redirect_uri": "http://kb.example.test/callback",
        }, headers=auth)
        assert rejected.status_code == 400
        page = client.get("/api/v1/oauth/cli/authorize", params=query, headers=auth)
        assert page.status_code == 200
        assert "password" not in page.text.lower()
        assert 'type="password"' not in page.text
        assert "Approve and return to the terminal" in page.text
        assert 'class="switch"' in page.text
        form = urlencode([
            ("redirect_uri", redirect_uri),
            ("state", state),
            ("code_challenge", challenge),
            ("scope", "docs:read"),
            ("scope", "ingest:write"),
            ("confirm", "yes"),
        ])
        approved = client.post(
            "/api/v1/oauth/cli/authorize",
            headers={**auth, "Content-Type": "application/x-www-form-urlencoded"},
            content=form,
            follow_redirects=False,
        )
        assert approved.status_code == 302, approved.text
        issued = dict(parse_qsl(urlsplit(approved.headers["location"]).query))
        before = client.get("/api/v1/api-keys", headers=auth).json()
        tampered = client.post("/api/v1/oauth/cli/token", json={
            "grant_type": "authorization_code",
            "client_id": "deltarag-cli",
            "code": issued["code"],
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "state": "tampered",
        })
        assert tampered.status_code == 400
        assert client.get("/api/v1/api-keys", headers=auth).json() == before

        again = client.post(
            "/api/v1/oauth/cli/authorize",
            headers={**auth, "Content-Type": "application/x-www-form-urlencoded"},
            content=urlencode([
                ("redirect_uri", redirect_uri),
                ("state", state),
                ("code_challenge", challenge),
                ("scope", "docs:read"),
                ("confirm", "yes"),
            ]),
            follow_redirects=False,
        )
        code = dict(parse_qsl(urlsplit(again.headers["location"]).query))["code"]
        traded = client.post("/api/v1/oauth/cli/token", json={
            "grant_type": "authorization_code",
            "client_id": "deltarag-cli",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "state": state,
        })
        assert traded.status_code == 200, traded.text
        token = traded.json()["access_token"]
        assert token.startswith("dr_")
        listed = client.get(
            "/api/v1/tools/collections",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert listed.status_code == 200


def test_remote_documents_match_versions_and_stay_in_their_workspace(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("DELTARAG_API_KEY", raising=False)
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "deltarag.cli.main._remote_health",
        lambda _host: {"status": "ok", "version": "0.3.5"},
    )
    calls = {"n": 0}
    with TestClient(create_app(_service(tmp_path))) as client:
        alice, alice_auth = _register(client, "alice")
        _bob, bob_auth = _register(client, "bob")

        def issue(auth: dict, name: str, scopes: list[str]) -> str:
            home = client.get("/api/v1/auth/status", headers=auth).json()["current_user"]["home_tenant_id"]
            created = client.post(
                f"/api/v1/workspaces/{home}/api-keys",
                headers=auth,
                json={"name": name, "scopes": scopes},
            )
            assert created.is_success, created.text
            return created.json()["plaintext"]

        alice_key = issue(alice_auth, "cli", ["docs:read", "ingest:write", "docs:delete"])
        bob_key = issue(bob_auth, "cli", ["docs:read", "ingest:write", "docs:delete"])
        readonly = issue(alice_auth, "read", ["docs:read"])

        def send(host: str, key: str, method: str, path: str, body, params):
            calls["n"] += 1
            response = client.request(
                method, path, headers={"Authorization": f"Bearer {key}"}, json=body, params=params,
            )
            try:
                payload = response.json()
            except ValueError:
                payload = {"detail": response.text}
            return response.status_code, payload

        monkeypatch.setattr("deltarag.cli.remote._send", send)
        alice_host = "http://127.0.0.1:9"
        bob_host = "http://127.0.0.1:8"
        assert main(["--host", alice_host, "login", "--api-key", alice_key]) == 0
        capsys.readouterr()
        assert main(["search", "remote-only-marker"]) in {0, 1}
        capsys.readouterr()
        assert calls["n"] == 0

        created = _json(capsys, main([
            "--host", alice_host, "--json", "kb", "create", "notes", "--description", "Alice",
        ]))
        assert created["collection"]["name"] == "notes"
        note = tmp_path / "note.md"
        note.write_text("# Hello\n\nThe limit is 200.\n", encoding="utf-8")
        added = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "add", str(note), "--kb", "notes",
        ]))
        changed = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "update", "note.md",
            "--kb", "notes", "--text", "# Hello\n\nThe limit is 400.\n",
        ]))
        assert changed["version"] == added["version"] + 1
        history = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "history", "note.md", "--kb", "notes",
        ]))
        assert sorted(item["version"] for item in history["versions"]) == [
            added["version"], changed["version"],
        ]
        diff = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "diff", "note.md",
            "--kb", "notes", "--from", str(added["version"]), "--to", str(changed["version"]),
        ]))
        assert diff["version_a"] == added["version"]
        assert diff["version_b"] == changed["version"]
        fetched = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "get", "note.md", "--kb", "notes",
        ]))
        assert "400" in fetched["content"]
        _json(capsys, main([
            "--host", alice_host, "--json", "doc", "delete", "note.md", "--kb", "notes",
        ]))
        listed = _json(capsys, main([
            "--host", alice_host, "--json", "doc", "list", "--kb", "notes", "--include-deleted",
        ]))
        assert listed["documents"][0]["is_deleted"] is True
        assert listed["documents"][0]["current_version"] >= changed["version"]

        assert main(["--host", bob_host, "login", "--api-key", bob_key]) == 0
        capsys.readouterr()
        bob_list = _json(capsys, main(["--host", bob_host, "--json", "kb", "list"]))
        assert "notes" not in {item["name"] for item in bob_list["collections"]}
        assert alice["home_tenant_id"] != client.get(
            "/api/v1/auth/status", headers=bob_auth,
        ).json()["current_user"]["home_tenant_id"]

        read_host = "http://127.0.0.1:7"
        assert main(["--host", read_host, "login", "--api-key", readonly]) == 0
        capsys.readouterr()
        assert main([
            "--host", read_host, "doc", "add", str(note), "--kb", "notes",
        ]) == 5
        assert "error: forbidden:" in capsys.readouterr().err


async def test_cli_login_code_is_shared_across_connections(tmp_path: Path) -> None:
    from deltarag.storage.sqlite import SqliteStorage

    database = tmp_path / "codes.db"
    first = SqliteStorage(database)
    second = SqliteStorage(database)
    await first.init()
    await second.init()
    try:
        await first.put_cli_auth_code(
            code="one-time",
            user_id="user",
            tenant_id="workspace",
            redirect_uri="http://127.0.0.1:9/callback",
            challenge="challenge",
            scopes=["docs:read"],
            state="state",
            expires_at="2099-01-01T00:00:00+00:00",
        )
        shared = await second.pop_cli_auth_code("one-time")
        assert shared is not None
        assert shared["tenant_id"] == "workspace"
        assert await first.pop_cli_auth_code("one-time") is None
    finally:
        await first.close()
        await second.close()


def test_serve_port_overrides_the_config_file(tmp_path, monkeypatch) -> None:
    from deltarag.quickstart import serve_process

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_PORT", raising=False)
    (tmp_path / "deltarag.yaml").write_text("server:\n  port: 8000\n", encoding="utf-8")
    captured: dict[str, int] = {}

    def run(_app, **kwargs):
        captured["port"] = kwargs["port"]
        raise SystemExit(0)

    monkeypatch.setattr("uvicorn.run", run)
    with pytest.raises(SystemExit):
        serve_process(port=8123, no_browser=True, home=str(tmp_path / "home"))
    assert captured["port"] == 8123
    assert os.environ.get("DELTARAG_LOOPBACK_OWNER") is None
