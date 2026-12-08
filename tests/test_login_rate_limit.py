from __future__ import annotations

from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces import login_limiter
from deltarag.interfaces.api import create_app

ACCOUNT = {"email": "owner@example.test", "username": "Owner", "password": "password123"}
LOGIN = "/api/v1/auth/login"
SESSION = "/api/v1/auth/session"


def test_login_and_session_share_peer_lockout_and_success_resets_failures(tmp_path, monkeypatch):
    timestamp = 100.0
    monkeypatch.setattr(login_limiter, "monotonic", lambda: timestamp)
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "logins.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.server.trusted_proxy_ips = ("10.0.0.2",)
    with TestClient(create_app(DeltaRAGService(cfg)), client=("10.0.0.2", 30000)) as client:
        assert client.post("/api/v1/auth/register", json=ACCOUNT).is_success
        client.cookies.clear()
        peer = {"X-Forwarded-For": "192.0.2.10"}
        other_peer = {"X-Forwarded-For": "192.0.2.11"}
        for endpoint in [LOGIN, SESSION, LOGIN, SESSION, LOGIN]:
            bad = {**ACCOUNT, "email": ACCOUNT["email"].upper(), "password": "incorrect"}
            assert client.post(endpoint, json=bad, headers=peer).status_code == 401
        blocked = client.post(SESSION, json=ACCOUNT, headers=peer)
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == "300"
        assert client.post(SESSION, json=ACCOUNT, headers=other_peer).is_success
        assert client.post(LOGIN, json=ACCOUNT, headers=peer).status_code == 429

        timestamp += 301
        bad = {**ACCOUNT, "password": "incorrect"}
        for _ in range(4):
            assert client.post(LOGIN, json=bad).status_code == 401
        assert client.post(SESSION, json=ACCOUNT).is_success
        for _ in range(5):
            assert client.post(SESSION, json=bad).status_code == 401
        assert client.post(LOGIN, json=ACCOUNT).status_code == 429
