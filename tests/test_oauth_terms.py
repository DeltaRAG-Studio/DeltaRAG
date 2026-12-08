from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from test_usage_api_interop import _make_service

from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.interfaces.api import create_app
from deltarag.oauth_terms import TERMS_VERSION

TERMS_PATH = "/api/v1/auth/terms"


def _configure_github(client: TestClient, *, email: str) -> dict:
    registration = client.post(
        "/api/v1/auth/register",
        json={"email": email, "username": "Owner", "password": "password123"},
    )
    assert registration.is_success, registration.text
    config = client.put(
        "/api/v1/identity/config",
        json={"oauth": {"github": {"enabled": True, "client_id": "test", "client_secret": "test"}}},
    )
    assert config.is_success, config.text
    assert client.post("/api/v1/auth/logout").is_success
    return registration.json()["user"]


def _oauth_login(client: TestClient, *, legacy_consent: bool = False) -> None:
    params = {"mode": "login"}
    if legacy_consent:
        params.update(terms="1", terms_version=TERMS_VERSION)
    start = client.get(
        "/api/v1/auth/oauth/github/start",
        params=params,
        follow_redirects=False,
    )
    assert start.status_code == 302
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    callback = client.get(
        "/api/v1/auth/oauth/github/callback",
        params={"code": "from-provider", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 302 and callback.headers["location"] == "/overview"


def _current_user(client: TestClient) -> dict:
    return client.get("/api/v1/auth/status").json()["current_user"]


def test_new_oauth_account_accepts_terms_after_sign_in(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "deltarag.interfaces.routers.identity.exchange_oauth",
        AsyncMock(return_value={"subject": "github-new", "email": "new@example.test", "username": "New"}),
    )
    with TestClient(create_app(_make_service(tmp_path))) as client:
        _configure_github(client, email="owner@example.test")
        terms = {"accept_terms": True, "terms_version": TERMS_VERSION}
        assert client.post(TERMS_PATH, json=terms).status_code == 401
        _oauth_login(client)
        pending = _current_user(client)
        assert pending["required_terms_version"] == TERMS_VERSION
        assert pending["terms_accepted_at"] == ""
        assert pending["home_tenant_id"] != "default"

        blocked = client.get("/api/v1/collections")
        assert blocked.status_code == 403
        assert blocked.json()["detail"]["code"] == "terms_required"
        credential = {"Authorization": f"Bearer {client.cookies[SESSION_COOKIE_NAME]}"}
        assert client.get("/api/v1/collections", headers=credential).status_code == 403
        assert client.post(TERMS_PATH, json={**terms, "accept_terms": False}).status_code == 422
        assert client.post(TERMS_PATH, json={**terms, "terms_version": "old"}).status_code == 409
        assert client.post("/api/v1/auth/logout").is_success

        _oauth_login(client, legacy_consent=True)
        assert _current_user(client)["required_terms_version"] == TERMS_VERSION
        assert client.post(TERMS_PATH, json=terms).is_success
        user = _current_user(client)
        assert user["required_terms_version"] is None
        assert user["terms_version"] == TERMS_VERSION
        assert user["terms_accepted_at"]
        assert user["home_tenant_id"] == pending["home_tenant_id"]
        assert client.get("/api/v1/collections").is_success
        assert client.post(TERMS_PATH, json=terms).is_success
        assert _current_user(client)["terms_accepted_at"] == user["terms_accepted_at"]

        assert client.post("/api/v1/auth/logout").is_success
        _oauth_login(client)
        assert _current_user(client)["terms_accepted_at"] == user["terms_accepted_at"]
        assert client.get("/api/v1/collections").is_success


def test_oauth_login_by_existing_email_keeps_previous_consent(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "deltarag.interfaces.routers.identity.exchange_oauth",
        AsyncMock(return_value={"subject": "github-owner", "email": "owner@example.test", "username": "Owner"}),
    )
    with TestClient(create_app(_make_service(tmp_path))) as client:
        owner = _configure_github(client, email="owner@example.test")
        _oauth_login(client)
        user = _current_user(client)
        assert user["user_id"] == owner["user_id"]
        assert user["required_terms_version"] is None
        assert user["terms_accepted_at"] == owner["terms_accepted_at"]
        assert client.get("/api/v1/collections").is_success
