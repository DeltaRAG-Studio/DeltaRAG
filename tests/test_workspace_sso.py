"""Enterprise OIDC contract over the real Studio HTTP listener and both databases."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlsplit

import httpx
import jwt
import pytest
import test_mcp_readonly_client
from cryptography.hazmat.primitives.asymmetric import rsa
from test_mcp_readonly_client import studio_url
from test_platform_oauth_hardening import TestIdentityProvider as PlatformIdp
from test_platform_oauth_hardening import configure as configure_platform_oauth
from test_usage_api_interop import _register_admin

from deltarag import workspace_oidc as oidc
from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.interfaces.routers.workspace_sso import CALLBACK
from deltarag.oauth_terms import TERMS_VERSION

query_config = test_mcp_readonly_client.query_config
ISSUER = "https://idp.example.test/enterprise"
CLIENT_ID = "deltarag-test-client"
FIXTURE_SECRET = "test-only-oidc-secret"


class FixtureIdp:
    """An isolated, locally signed provider; no external HTTP or user credentials."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwk = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key())), "kid": "active"}
        self.codes: dict = {}

    async def request(self, url, *, form=None, authorization=""):
        if url == ISSUER + "/.well-known/openid-configuration":
            return {
                "issuer": ISSUER,
                "authorization_endpoint": ISSUER + "/authorize",
                "token_endpoint": ISSUER + "/token",
                "jwks_uri": ISSUER + "/keys",
                "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"],
            }
        if url == ISSUER + "/keys":
            return {"keys": [self.jwk]}
        assert url == ISSUER + "/token"
        assert authorization == "Basic " + base64.b64encode(f"{CLIENT_ID}:{FIXTURE_SECRET}".encode()).decode()
        callback, proof, claims = self.codes.pop(form["code"])
        assert form["redirect_uri"] == callback
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        assert proof == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return {"id_token": jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "active"})}

    def authorize(self, browser_url, **claims):
        params = dict(parse_qsl(urlsplit(browser_url).query))
        assert urlsplit(browser_url).netloc == "idp.example.test"
        assert params["client_id"] == CLIENT_ID
        assert params["response_type"] == "code"
        assert params["code_challenge_method"] == "S256"
        assert "openid" in params["scope"].split()
        now = int(datetime.now(UTC).timestamp())
        code = f"fixture-{len(self.codes)}"
        token_claims = {
            "iss": ISSUER, "sub": "operator", "aud": CLIENT_ID,
            "iat": now, "exp": now + 120, "nonce": params["nonce"],
            "email": "owner@example.com", "email_verified": True, **claims,
        }
        self.codes[code] = (params["redirect_uri"], params["code_challenge"], token_claims)
        return {"state": params["state"], "code": code, "iss": ISSUER}


def from_callback(response, expected):
    assert response.status_code == 303
    assert response.headers["location"] == expected


def rejected_callback(response, reason):
    assert response.status_code == 303
    assert reason in dict(parse_qsl(urlsplit(response.headers["location"]).query))["oauth_error"]
    assert SESSION_COOKIE_NAME + "=" not in response.headers.get("set-cookie", "")


async def workspace(client, name):
    result = await client.post("/api/v1/tenants", json={"name": name, "plan": "enterprise"})
    assert result.is_success, result.text
    return result.json()["tenant_id"]


def sso_settings(tenant):
    return f"/api/v1/tenants/{tenant}/sso"


async def save_workspace_sso(client, tenant, *, revision="", secret=FIXTURE_SECRET):
    result = await client.put(sso_settings(tenant), json={
        "issuer": ISSUER, "client_id": CLIENT_ID, "client_secret": secret, "revision": revision,
    })
    assert result.is_success, result.text
    assert FIXTURE_SECRET not in result.text
    return result.json()


async def begin_signed_in(client, path, action):
    response = await client.post(path + "/" + action)
    assert response.is_success, response.text
    assert "HttpOnly" in response.headers["set-cookie"]
    authorization_url = response.json()["authorization_url"]
    assert dict(parse_qsl(urlsplit(authorization_url).query))["prompt"] == "login"
    return authorization_url


async def test_workspace_sso_optional_sign_in_is_scoped_and_requires_intent(query_config, monkeypatch):
    provider = FixtureIdp()
    monkeypatch.setattr(oidc, "_json_request", provider.request)
    async with (
        studio_url(query_config) as url,
        httpx.AsyncClient(base_url=url, headers={"Origin": url}, trust_env=False) as owner,
        httpx.AsyncClient(base_url=url, trust_env=False) as external,
    ):
        await _register_admin(owner)
        login = await owner.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "password123"})
        assert login.is_success
        native = (await owner.get("/api/v1/auth/status")).json()
        owner_id = native["current_user"]["user_id"]
        assert (await owner.put("/api/v1/identity/config", json={"public_base_url": url})).is_success
        tenant = await workspace(owner, "SSO fixture A")
        other = await workspace(owner, "SSO fixture B")
        path = sso_settings(tenant)
        assert (await owner.get("/api/v1/tenants/default/sso")).status_code == 404
        assert (await external.get(path)).status_code == 403
        initial = (await owner.get(path)).json()
        assert not initial["enabled"] and initial["callback_url"] == url + CALLBACK

        approved = {"issuer": ISSUER, "client_id": CLIENT_ID, "client_secret": FIXTURE_SECRET}
        assert (await owner.put(path, json=approved, headers={"Origin": "https://other.example.test"})).status_code == 403
        too_long_secret = FIXTURE_SECRET * 300
        malformed = await owner.put(path, json={**approved, "client_secret": too_long_secret})
        assert malformed.status_code == 422 and FIXTURE_SECRET not in malformed.text
        draft = await save_workspace_sso(owner, tenant)
        assert draft["has_secret"] and not draft["enabled"] and not draft["tested_at"]
        assert draft["options"]["scopes"] == "openid email" and draft["options"]["force_sso"] is False
        custom = await owner.put(path, json={
            **approved, "revision": draft["revision"], "client_secret": "",
            "options": {
                "display_name": "Acme", "scopes": "openid profile email",
                "allowed_domains": ["Example.COM"], "force_sso": True,
            },
        })
        assert custom.is_success, custom.text
        assert FIXTURE_SECRET not in custom.text
        assert custom.json()["options"]["display_name"] == "Acme"
        assert custom.json()["options"]["allowed_domains"] == ["example.com"]
        assert custom.json()["options"]["force_sso"] is True
        restored = await owner.put(path, json={
            **approved, "revision": custom.json()["revision"], "client_secret": "",
        })
        assert restored.is_success, restored.text
        draft = restored.json()
        assert draft["options"]["force_sso"] is False
        prerequisites = {"enabled": True, "revision": draft["revision"]}
        assert (await owner.post(path + "/enabled", json=prerequisites)).status_code == 400
        test = provider.authorize(await begin_signed_in(owner, path, "test"))
        rejected_callback(await external.get(CALLBACK, params=test), "this browser")
        from_callback(await owner.get(CALLBACK, params=test), "/settings/profile?sso_tested=1")
        rejected_callback(await owner.get(CALLBACK, params=test), "expired")
        assert (await owner.get(path)).json()["tested_at"]
        enabled = (await owner.post(path + "/enabled", json=prerequisites)).json()
        assert enabled["enabled"]

        # A verified enterprise email does not select or link the existing local account.
        login = await external.get(enabled["login_url"])
        rejected_callback(
            await external.get(CALLBACK, params=provider.authorize(login.headers["location"])),
            "explicitly link",
        )
        assert not (await external.get("/api/v1/auth/status")).json()["current_user"]
        binding = provider.authorize(await begin_signed_in(owner, path, "bind"))
        from_callback(await owner.get(CALLBACK, params=binding), "/settings/profile?linked=enterprise-sso")
        assert (await owner.get(path)).json()["linked"]
        login = await external.get(enabled["login_url"])
        from_callback(await external.get(CALLBACK, params=provider.authorize(login.headers["location"])), "/overview")
        status = (await external.get("/api/v1/auth/status")).json()
        assert status["current_user"]["user_id"] == owner_id
        assert status["active_tenant"]["tenant_id"] == tenant
        assert status["current_user"]["sso_workspace_id"] == tenant
        assert status["current_user"]["role"] == "member"
        assert status["current_user"]["tenant_ids"] == [tenant]
        assert [item["tenant_id"] for item in status["tenants"]] == [tenant]
        assert (await external.get(path)).json()["can_manage"] is False
        assert (await external.get("/api/v1/collections")).is_success
        assert (await external.put("/api/v1/identity/config", json={"public_base_url": url})).status_code == 403
        assert (await external.post("/api/v1/tenants", json={"name": "Another workspace"})).status_code == 403
        assert (await external.post("/api/v1/auth/switch-tenant", json={"tenant_id": other})).status_code == 403
        assert (await external.post("/api/v1/auth/switch-tenant", json={"tenant_id": tenant})).is_success
        assert (await external.patch("/api/v1/auth/profile", json={"username": "changed"})).status_code == 401
        assert (await external.post("/api/v1/auth/change-password", json={
            "current_password": "fixture-password", "new_password": "unused-fixture-password",
        })).status_code == 401
        assert (await external.get("/api/v1/me/settings/models")).status_code == 403
        assert (await external.get(f"/api/v1/me/workspaces/{tenant}/connectors")).status_code == 403
        assert (await external.post(path + "/bind", headers={"Origin": url})).status_code == 403

        # Only the native password session can start linking a platform provider,
        # even though both sessions refer to the same user.
        platform_idp = PlatformIdp(monkeypatch)
        platform = await configure_platform_oauth(owner)
        await platform_idp.start(owner, platform["id"], binding=True)
        denied = await external.get(
            f"/api/v1/auth/oauth/{platform['id']}/start?mode=bind", headers={"Sec-Fetch-Site": "same-origin"},
        )
        assert denied.headers["location"].startswith("/login?oauth_error=")
        await external.post("/api/v1/auth/logout")

        # Same issuer, same subject, same verified email, but a different workspace.
        other_path = sso_settings(other)
        other_draft = await save_workspace_sso(owner, other)
        other_test = provider.authorize(await begin_signed_in(owner, other_path, "test"))
        from_callback(await owner.get(CALLBACK, params=other_test), "/settings/profile?sso_tested=1")
        other_enabled = (await owner.post(
            other_path + "/enabled", json={"enabled": True, "revision": other_draft["revision"]},
        )).json()
        login = await external.get(other_enabled["login_url"])
        rejected_callback(
            await external.get(CALLBACK, params=provider.authorize(login.headers["location"])),
            "explicitly link",
        )

        employee = "new.employee@example.test"
        invite = await owner.post(
            f"/api/v1/tenants/{tenant}/invitations", json={"email": employee, "role": "viewer"},
        )
        assert invite.is_success, invite.text
        token = invite.json()["token"]
        preview = await external.get("/api/v1/auth/invitations/preview", params={"token": token})
        assert preview.json()["sso_available"]
        start_invite = "/api/v1/auth/sso/invitation/start"
        attempt = (await external.get(start_invite, params={"invite": token})).headers["location"]
        rejected_callback(
            await external.get(CALLBACK, params=provider.authorize(
                attempt, sub="new-employee", email=employee, email_verified=False,
            )),
            "email_verified",
        )
        attempt = (await external.get(start_invite, params={"invite": token})).headers["location"]
        from_callback(await external.get(
            CALLBACK, params=provider.authorize(attempt, sub="new-employee", email=employee),
        ), "/overview")
        new_account = (await external.get("/api/v1/auth/status")).json()
        assert new_account["active_tenant"]["tenant_id"] == tenant
        assert new_account["current_user"]["role"] == "viewer"
        assert new_account["current_user"]["required_terms_version"] == TERMS_VERSION
        assert other not in new_account["current_user"]["tenant_ids"]
        assert (await external.post("/api/v1/auth/terms", json={
            "terms_version": TERMS_VERSION, "accept_terms": True,
        })).is_success
        member = (await external.get(path)).json()
        assert member["linked"] and not member["can_manage"] and not member["has_secret"]
        assert member["options"] == {"display_name": "", "force_sso": False}
        assert (await external.get(other_path)).status_code == 403
        assert (await external.put(path, json=approved, headers={"Origin": url})).status_code == 403
        assert (await external.get("/api/v1/auth/invitations/preview", params={"token": token})).status_code == 400

        # A draft edit invalidates callbacks and enterprise sessions, not native sessions.
        attempt = (await external.get(enabled["login_url"])).headers["location"]
        next_draft = await save_workspace_sso(owner, tenant, revision=enabled["revision"], secret="")
        assert not next_draft["enabled"] and not next_draft["tested_at"]
        assert (await external.get("/api/v1/auth/status")).json()["current_user"] is None
        rejected_callback(
            await external.get(CALLBACK, params=provider.authorize(attempt, sub="new-employee", email=employee)),
            "configuration changed",
        )
        assert (await external.get("/api/v1/auth/status")).json()["current_user"] is None
        assert (await owner.get("/api/v1/auth/status")).json()["current_user"]["user_id"] == owner_id


@pytest.mark.parametrize("changed", [
    {"nonce": "another-attempt"}, {"aud": "another-app"}, {"iss": "https://other.example.test"},
    {"exp": 1}, {"aud": [CLIENT_ID, "other-app"], "azp": "other-app"},
])
def test_oidc_requires_id_token_for_the_same_attempt(changed):
    provider = FixtureIdp()
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "iss": ISSUER, "sub": "fixture-user", "aud": CLIENT_ID, "iat": now,
        "exp": now + 120, "nonce": "current-attempt", **changed,
    }
    token = jwt.encode(claims, provider.key, algorithm="RS256", headers={"kid": "active"})
    with pytest.raises(oidc.OIDCError):
        oidc._claims(token, {"keys": [provider.jwk]}, issuer=ISSUER, client_id=CLIENT_ID, nonce="current-attempt")


async def test_oidc_discovery_requires_public_tls_destination():
    with pytest.raises(oidc.OIDCError, match="HTTPS"):
        await oidc.discover("http://example.test")
    with pytest.raises(oidc.OIDCError, match="valid response"):
        await oidc.discover("https://127.0.0.1")
