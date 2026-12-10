from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa

from deltarag import platform_oauth
from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import IDENTITY_CONFIG_KEY
from deltarag.interfaces.api import create_app

_BASE = "https://studio.example.test"
_ISSUER = "https://id.example.test"
_OWNER = "owner@example.test"
_PASSWORD = "local-test-password"
_CONFIG = "/api/v1/identity/config"


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def studio(request, tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "oauth.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    cfg.server.host = "127.0.0.1"
    cfg.models.embedding.provider = "mock"
    if request.param == "sqlite":
        svc = DeltaRAGService(cfg)
        app = create_app(svc)
        await svc.start()
        try:
            yield app, svc
        finally:
            await svc.stop()
        return
    dsn = os.getenv("DELTARAG_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DELTARAG_TEST_POSTGRES_DSN for the PostgreSQL OAuth regression.")

    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    database = f"oauth_regression_{uuid4().hex}"
    cfg.storage.backend = "postgres"
    cfg.storage.postgres_dsn = make_conninfo(dsn, dbname=database)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        await admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            async with await psycopg.AsyncConnection.connect(
                cfg.storage.postgres_dsn, autocommit=True,
            ) as conn:
                schema = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"
                await conn.execute(schema.read_text(encoding="utf-8"))
            svc = DeltaRAGService(cfg)
            app = create_app(svc)
            await svc.start()
            try:
                yield app, svc
            finally:
                await svc.stop()
        finally:
            await admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


def browser(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=_BASE)


def configured_provider(**updates):
    return {
        "name": "Test identity", "enabled": True, "client_id": "delta-studio",
        "client_secret": "test-credential", "authorize_url": _ISSUER + "/authorize",
        "token_url": _ISSUER + "/token", "userinfo_url": _ISSUER + "/profile",
        "issuer": _ISSUER, "jwks_url": _ISSUER + "/keys", **updates,
    }


async def register(client):
    result = await client.post("/api/v1/auth/register", json={
        "email": _OWNER, "username": "Owner", "password": _PASSWORD,
    })
    assert result.status_code == 200, result.text
    return result.json()


async def login(client):
    result = await client.post("/api/v1/auth/login", json={"email": _OWNER, "password": _PASSWORD})
    assert result.is_success, result.text
    return result.json()


async def configure(client, **updates):
    resp = await client.put(_CONFIG, json={"oauth": {"custom": [configured_provider(**updates)]}})
    assert resp.status_code == 200, resp.text
    custom, = resp.json()["oauth"]["custom"]
    assert custom["configuration_error"] == ""
    assert "client_secret" not in custom and "identity_namespace" not in custom
    return custom


class TestIdentityProvider:
    __test__ = False

    def __init__(self, monkeypatch):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.key = key
        self.public_key = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        self.public_key.update(kid="test-key", alg="RS256", use="sig")
        self.nonce = ""
        self.challenge = ""
        self.email = _OWNER
        self.subject = "provider-subject"
        self.profile_subject = ""
        self.audience = "delta-studio"
        self.calls = []
        self.redirect = False

        async def public_dest(url):
            return ["1.1.1.1"]

        monkeypatch.setattr(platform_oauth, "public_addresses", public_dest)
        monkeypatch.setattr(platform_oauth, "_custom_oauth_client", lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(self.respond),
        ))

    def respond(self, req):
        assert req.url.host == "1.1.1.1"
        assert req.headers["host"] == "id.example.test"
        assert req.extensions["sni_hostname"] == "id.example.test"
        self.calls.append(req.url.path)
        if self.redirect:
            return httpx.Response(302, headers={"Location": _ISSUER + "/never-follow"})
        if req.url.path == "/token":
            form = parse_qs(req.content.decode())
            assert platform_oauth.pkce_challenge(form["code_verifier"][0]) == self.challenge
            now = int(datetime.now(UTC).timestamp())
            token = jwt.encode({
                "iss": _ISSUER, "aud": self.audience, "nonce": self.nonce,
                "sub": self.subject, "iat": now, "exp": now + 300,
            }, self.key, algorithm="RS256", headers={"kid": "test-key"})
            payload = {"access_token": "fixture-access-token", "id_token": token}
        elif req.url.path == "/keys":
            payload = {"keys": [self.public_key]}
        else:
            assert req.url.path == "/profile"
            payload = {
                "sub": self.profile_subject or self.subject,
                "email": self.email, "email_verified": True,
            }
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))

    async def start(self, client, provider, *, binding=False):
        resp = await client.get(
            f"/api/v1/auth/oauth/{provider}/start", params={"mode": "bind"} if binding else None,
            headers={"Sec-Fetch-Site": "same-origin"},
        )
        assert resp.status_code == 302, resp.text
        assert "no-store" in resp.headers["cache-control"]
        parts = urlsplit(resp.headers["location"])
        assert parts.netloc == "id.example.test", resp.headers["location"]
        query = parse_qs(parts.query)
        assert query["code_challenge_method"] == ["S256"]
        self.nonce = query["nonce"][0]
        self.challenge = query["code_challenge"][0]
        return query["state"][0]


async def callback(client, provider, state):
    return await client.get(
        f"/api/v1/auth/oauth/{provider}/callback", params={"code": "fixture-code", "state": state},
    )


async def test_custom_oauth_does_not_auto_link_and_supports_explicit_binding(studio, monkeypatch):
    app, svc = studio
    idp = TestIdentityProvider(monkeypatch)
    async with browser(app) as owner, browser(app) as visiting:
        registered = await register(owner)
        provider = (await configure(owner))["id"]

        flow = await idp.start(visiting, provider)
        rejected = await callback(visiting, provider, flow)
        assert "existing%20account" in rejected.headers["location"]
        assert SESSION_COOKIE_NAME not in visiting.cookies
        status = await svc.rbac.get_status(registered["token"])
        assert status["current_user"]["oauth_accounts"] == []

        await login(owner)
        offsite = await owner.get(
            f"/api/v1/auth/oauth/{provider}/start?mode=bind", headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert "/login?oauth_error=" in offsite.headers["location"]
        binding = await idp.start(owner, provider, binding=True)
        linked = await callback(owner, provider, binding)
        assert linked.headers["location"] == f"/settings/profile?linked={provider}"
        finished = await svc.rbac.get_status(owner.cookies[SESSION_COOKIE_NAME])
        assert finished["current_user"]["oauth_accounts"][0]["provider"] == provider

        later = await idp.start(visiting, provider)
        assert (await callback(visiting, provider, later)).headers["location"] == "/overview"
        assert (await svc.rbac.resolve_session(visiting.cookies[SESSION_COOKIE_NAME]))["role"] == "admin"


async def test_same_browser_and_atomic_callback_before_outbound_io(studio, monkeypatch):
    app, _ = studio
    idp = TestIdentityProvider(monkeypatch)
    idp.email = "new@example.test"
    async with browser(app) as owner, browser(app) as user, browser(app) as other:
        await register(owner)
        provider = (await configure(owner))["id"]
        flow = await idp.start(user, provider)
        assert "/login?oauth_error=" in (await callback(other, provider, flow)).headers["location"]
        assert idp.calls == []
        responses = await asyncio.gather(callback(user, provider, flow), callback(user, provider, flow))
        assert [response.headers["location"] for response in responses].count("/overview") == 1
        assert idp.calls == ["/token", "/keys", "/profile"]
        assert SESSION_COOKIE_NAME in user.cookies


async def test_oauth_rejects_untrusted_config_and_checks_provider_response(studio, monkeypatch):
    app, svc = studio
    idp = TestIdentityProvider(monkeypatch)
    idp.email = "visitor@example.test"
    async with browser(app) as owner, browser(app) as user:
        await register(owner)
        invalid = await owner.put(_CONFIG, json={
            "oauth": {"custom": [configured_provider(token_url="http://id.example.test/token")]},
        })
        assert invalid.status_code == 422
        assert "test-credential" not in invalid.text
        assert await svc.storage.get_setting(IDENTITY_CONFIG_KEY) is None

        provider = (await configure(owner))["id"]
        flow = await idp.start(user, provider)
        idp.audience = "different-service"
        denied = await callback(user, provider, flow)
        assert "valid%20ID%20token" in denied.headers["location"]
        assert idp.calls == ["/token", "/keys"]

        flow = await idp.start(user, provider)
        idp.audience = "delta-studio"
        idp.profile_subject = "different-subject"
        denied = await callback(user, provider, flow)
        assert "inconsistent%20identity" in denied.headers["location"]
        assert idp.calls[-3:] == ["/token", "/keys", "/profile"]

        flow = await idp.start(user, provider)
        idp.calls.clear()
        idp.redirect = True
        denied = await callback(user, provider, flow)
        assert "/login?oauth_error=" in denied.headers["location"]
        assert SESSION_COOKIE_NAME not in user.cookies
        assert idp.calls == ["/token"]

        flow = await idp.start(user, provider)
        await configure(owner, id=provider, token_url=_ISSUER + "/replacement")
        idp.calls.clear()
        assert "/login?oauth_error=" in (await callback(user, provider, flow)).headers["location"]
        assert idp.calls == []



async def test_oauth_pending_states_have_a_durable_per_source_budget(studio, monkeypatch):
    app, _ = studio
    idp = TestIdentityProvider(monkeypatch)
    idp.email = "visitor@example.test"
    monkeypatch.setattr(platform_oauth, "_FLOWS_PER_SOURCE", 1)
    async with (
        browser(app) as owner,
        browser(app) as first,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, client=("192.0.2.12", 1234)), base_url=_BASE,
        ) as other,
    ):
        await register(owner)
        provider = (await configure(owner))["id"]
        original = await idp.start(first, provider)
        denied = await first.get(
            f"/api/v1/auth/oauth/{provider}/start", headers={"X-Forwarded-For": "192.0.2.13"},
        )
        assert "busy" in denied.headers["location"]
        assert idp.calls == []
        assert await idp.start(other, provider) != original
        cancelled = await first.get(f"/api/v1/auth/oauth/{provider}/callback", params={
            "error": "access_denied", "state": original,
        })
        assert "complete%20sign-in" in cancelled.headers["location"]
        assert await idp.start(first, provider) != original
        assert idp.calls == []


async def test_existing_built_in_provider_uses_the_same_once_only_state(studio, monkeypatch):
    from deltarag.interfaces.routers import identity as routes

    app, _ = studio
    calls = []

    async def built_in(**request):
        calls.append(request["provider"])
        return {"subject": "built-in-test-id", "email": _OWNER, "username": "Owner"}

    monkeypatch.setattr(routes, "exchange_oauth", built_in)
    async with browser(app) as owner, browser(app) as visiting:
        await register(owner)
        configured = await owner.put(_CONFIG, json={
            "oauth": {"github": {"enabled": True, "client_id": "fixture", "client_secret": "fixture"}},
        })
        assert configured.is_success
        start = await visiting.get("/api/v1/auth/oauth/github/start")
        assert urlsplit(start.headers["location"]).hostname == "github.com"
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        assert (await callback(visiting, "github", state)).headers["location"] == "/overview"
        denied = await callback(visiting, "github", state)
        assert denied.headers["location"].startswith("/login?")
        assert calls == ["github"]
