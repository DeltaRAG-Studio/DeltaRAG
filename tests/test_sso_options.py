"""Administrator SSO options and the local sign-in break-glass rule."""

from __future__ import annotations

import pytest

from deltarag.workspace_oidc import OIDCError
from deltarag.workspace_sso import identity_from_claims, local_sign_in_allowed, normalize_options


def test_options_keep_defaults_and_normalize_admin_choices():
    assert normalize_options(None)["scopes"] == "openid email"
    assert normalize_options({})["admins_keep_password"] is True
    options = normalize_options({
        "display_name": "Acme",
        "scopes": "openid email openid profile",
        "auth_method": "client_secret_post",
        "prompt": "select_account",
        "allowed_domains": ["@Example.COM", "example.com"],
        "force_sso": True,
        "admins_keep_password": False,
        "require_email_verified": False,
    })
    assert options["scopes"] == "openid email profile"
    assert options["allowed_domains"] == ["example.com"]
    assert options["auth_method"] == "client_secret_post"
    assert options["force_sso"] is True
    assert options["admins_keep_password"] is False
    assert options["require_email_verified"] is False


@pytest.mark.parametrize("raw", [
    {"scopes": "email"},
    {"scopes": "openid " + " ".join(f"s{i}" for i in range(8))},
    {"auth_method": "none"},
    {"email_claim": "1email"},
    {"allowed_domains": ["not a host"]},
    {"force_sso": "yes"},
    {"extra": True},
    {"display_name": "x" * 41},
])
def test_options_reject_unsupported_values(raw):
    with pytest.raises(OIDCError):
        normalize_options(raw)


def test_identity_policy_checks_claim_domain_and_verification():
    options = normalize_options({
        "email_claim": "mail", "username_claim": "preferred", "allowed_domains": ["example.com"],
    })
    email, username = identity_from_claims(
        {"mail": "Person@Example.com", "email_verified": True, "preferred": "Ada"}, options,
    )
    assert (email, username) == ("person@example.com", "Ada")
    with pytest.raises(PermissionError, match="email_verified"):
        identity_from_claims({"mail": "person@example.com", "email_verified": False}, options)
    with pytest.raises(PermissionError, match="domain"):
        identity_from_claims({"mail": "person@other.test", "email_verified": True}, options)


def _state(*, force: bool, keep_admin: bool, enabled: bool = True) -> dict:
    return {
        "workspace_sso_configs": {
            "tn": {
                "enabled": enabled,
                "options": {
                    "force_sso": force, "admins_keep_password": keep_admin, "display_name": "Acme",
                },
            },
        },
        "tenants": [{"tenant_id": "tn", "owner_user_id": "owner"}],
    }


def _user(user_id: str, role: str = "member") -> dict:
    return {
        "user_id": user_id, "role": role, "tenant_id": "tn", "tenant_ids": ["tn"],
        "tenant_roles": {"tn": role},
    }


def test_force_sso_keeps_owner_and_optional_admin_password():
    forced = _state(force=True, keep_admin=False)
    with pytest.raises(PermissionError, match="Acme"):
        local_sign_in_allowed(forced, _user("member"))
    local_sign_in_allowed(forced, _user("owner"))
    with pytest.raises(PermissionError):
        local_sign_in_allowed(forced, _user("admin", "admin"))
    local_sign_in_allowed(_state(force=True, keep_admin=True), _user("admin", "admin"))
    local_sign_in_allowed(_state(force=True, keep_admin=False, enabled=False), _user("member"))
    local_sign_in_allowed(_state(force=False, keep_admin=False), _user("member"))
