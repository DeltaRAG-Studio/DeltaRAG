"""OAuth providers and SMTP delivery. English mail bodies live in mail_templates."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qsl, urlencode

import httpx

from deltarag import mail_templates
from deltarag.platform_oauth import (
    CUSTOM_IDENTITY_FIELDS,
    custom_config_error,
    custom_endpoint,
    custom_endpoints,
)
from deltarag.storage.base import StorageBackend

render_invite_email = mail_templates.render_invite_email
render_reset_email = mail_templates.render_reset_email
render_verification_email = mail_templates.render_verification_email

IDENTITY_CONFIG_KEY = "identity_provider_config"
WEBAUTHN_CHALLENGE_KEY = "webauthn_challenges"

_OAUTH = ("github", "google")


def _now() -> datetime:
    return datetime.now(UTC)


def default_identity_config() -> dict[str, Any]:
    return {
        "public_base_url": "",
        "oauth": {
            "github": {"enabled": False, "client_id": "", "client_secret": ""},
            "google": {"enabled": False, "client_id": "", "client_secret": ""},
            "custom": [],
        },
        "smtp": {
            "enabled": False,
            "host": "",
            "port": 587,
            "username": "",
            "password": "",
            "from_address": "",
            "from_name": "DeltaRAG",
            "security": "starttls",
            "require_verification": False,
            "allow_password_reset": False,
        },
        "state_secret": "",
    }


_CUSTOM_ID = re.compile(r"^oc_[a-z0-9]{8,16}$")


def _clean_custom(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "")
        if not _CUSTOM_ID.fullmatch(pid) or pid in seen:
            continue
        seen.add(pid)
        rows.append(
            {
                "id": pid,
                "name": str(item.get("name") or "")[:40],
                "enabled": bool(item.get("enabled")),
                "client_id": str(item.get("client_id") or "")[:200],
                "client_secret": str(item.get("client_secret") or ""),
                **{key: str(item.get(key) or "") for key in CUSTOM_IDENTITY_FIELDS[1:]},
                "identity_namespace": str(item.get("identity_namespace") or ""),
                "token_auth_method": str(item.get("token_auth_method") or "client_secret_post"),
                "scopes": str(item.get("scopes") or "openid email profile")[:200],
                "icon_url": str(item.get("icon_url") or "")[:300],
            }
        )
    return rows


def new_custom_id() -> str:
    return "oc_" + secrets.token_hex(5)


async def load_identity(storage: StorageBackend) -> dict[str, Any]:
    config, _ = await load_identity_version(storage)
    return config


async def load_identity_version(storage: StorageBackend) -> tuple[dict[str, Any], datetime | None]:
    row = await storage.get_setting(IDENTITY_CONFIG_KEY)
    data, version = row if row else ({}, None)
    merged = default_identity_config()
    if not isinstance(data, dict):
        return merged, version
    merged["public_base_url"] = str(data.get("public_base_url") or "").rstrip("/")
    merged["state_secret"] = str(data.get("state_secret") or "")
    oauth = data.get("oauth") if isinstance(data.get("oauth"), dict) else {}
    for provider in _OAUTH:
        current = oauth.get(provider) if isinstance(oauth.get(provider), dict) else {}
        merged["oauth"][provider] = {
            "enabled": bool(current.get("enabled")),
            "client_id": str(current.get("client_id") or ""),
            "client_secret": str(current.get("client_secret") or ""),
        }
    merged["oauth"]["custom"] = _clean_custom(oauth.get("custom"))
    smtp = data.get("smtp") if isinstance(data.get("smtp"), dict) else {}
    security = str(smtp.get("security") or "starttls")
    if security not in {"starttls", "ssl", "none"}:
        security = "starttls"
    merged["smtp"] = {
        "enabled": bool(smtp.get("enabled")),
        "host": str(smtp.get("host") or ""),
        "port": int(smtp.get("port") or 587),
        "username": str(smtp.get("username") or ""),
        "password": str(smtp.get("password") or ""),
        "from_address": str(smtp.get("from_address") or ""),
        "from_name": str(smtp.get("from_name") or "DeltaRAG")[:80],
        "security": security,
        "require_verification": bool(smtp.get("enabled") and smtp.get("require_verification")),
        "allow_password_reset": bool(smtp.get("enabled") and smtp.get("allow_password_reset")),
    }
    return merged, version


async def save_identity(storage: StorageBackend, config: dict[str, Any]) -> None:
    await storage.put_setting(IDENTITY_CONFIG_KEY, config)


def public_identity(config: dict[str, Any], *, base_url: str) -> dict[str, Any]:
    root = base_url.rstrip("/")
    oauth_out: dict[str, Any] = {}
    for provider in _OAUTH:
        item = config["oauth"][provider]
        oauth_out[provider] = {
            "enabled": bool(item["enabled"]),
            "client_id": item["client_id"],
            "has_secret": bool(item["client_secret"]),
            "callback_url": f"{root}/api/v1/auth/oauth/{provider}/callback" if root else "",
        }
    oauth_out["custom"] = [
        {
            "id": item["id"],
            "name": item["name"],
            "enabled": bool(item["enabled"]),
            "client_id": item["client_id"],
            "has_secret": bool(item["client_secret"]),
            "authorize_url": item["authorize_url"],
            "token_url": item["token_url"],
            "userinfo_url": item["userinfo_url"],
            "issuer": item["issuer"],
            "jwks_url": item["jwks_url"],
            "token_auth_method": item["token_auth_method"],
            "configuration_error": custom_config_error(item) if item.get("enabled") else "",
            "scopes": item["scopes"],
            "icon_url": item["icon_url"],
            "callback_url": f"{root}/api/v1/auth/oauth/{item['id']}/callback" if root else "",
        }
        for item in config["oauth"].get("custom") or []
    ]
    smtp = config["smtp"]
    return {
        "public_base_url": config.get("public_base_url") or "",
        "resolved_base_url": root,
        "oauth": oauth_out,
        "smtp": {
            "enabled": smtp["enabled"],
            "host": smtp["host"],
            "port": smtp["port"],
            "username": smtp["username"],
            "from_address": smtp["from_address"],
            "from_name": smtp["from_name"],
            "security": smtp["security"],
            "require_verification": smtp["require_verification"],
            "allow_password_reset": bool(smtp.get("allow_password_reset")),
            "has_password": bool(smtp["password"]),
        },
    }


def apply_identity_update(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    updated = json.loads(json.dumps(current))
    if not updated.get("state_secret"):
        updated["state_secret"] = secrets.token_hex(32)
    if "public_base_url" in patch and patch["public_base_url"] is not None:
        updated["public_base_url"] = str(patch["public_base_url"]).strip().rstrip("/")
    oauth_patch = patch.get("oauth") if isinstance(patch.get("oauth"), dict) else {}
    for provider in _OAUTH:
        incoming = oauth_patch.get(provider)
        if not isinstance(incoming, dict):
            continue
        slot = updated["oauth"][provider]
        if "enabled" in incoming:
            slot["enabled"] = bool(incoming["enabled"])
        if incoming.get("client_id") is not None:
            slot["client_id"] = str(incoming["client_id"]).strip()
        if incoming.get("clear_secret"):
            slot["client_secret"] = ""
        elif incoming.get("client_secret"):
            slot["client_secret"] = str(incoming["client_secret"]).strip()
    smtp_patch = patch.get("smtp") if isinstance(patch.get("smtp"), dict) else {}
    smtp = updated["smtp"]
    for key in ("enabled", "require_verification", "allow_password_reset"):
        if key in smtp_patch:
            smtp[key] = bool(smtp_patch[key])
    smtp["require_verification"] = bool(smtp["enabled"] and smtp["require_verification"])
    smtp["allow_password_reset"] = bool(smtp["enabled"] and smtp["allow_password_reset"])
    for key in ("host", "username", "from_address", "from_name"):
        if smtp_patch.get(key) is not None:
            smtp[key] = str(smtp_patch[key]).strip()
    if smtp_patch.get("port") is not None:
        smtp["port"] = max(1, min(65535, int(smtp_patch["port"])))
    if smtp_patch.get("security") in {"starttls", "ssl", "none"}:
        smtp["security"] = smtp_patch["security"]
    if smtp_patch.get("clear_password"):
        smtp["password"] = ""
    elif smtp_patch.get("password"):
        smtp["password"] = str(smtp_patch["password"])
    oauth_patch = patch.get("oauth") if isinstance(patch.get("oauth"), dict) else {}
    if isinstance(oauth_patch.get("custom"), list):
        if len(oauth_patch["custom"]) > 20:
            raise ValueError("At most 20 custom OAuth providers can be configured.")
        previous = {row["id"]: row for row in updated["oauth"].get("custom") or []}
        seen: set[str] = set()
        staged: list[dict[str, Any]] = []
        for raw in oauth_patch["custom"]:
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("id") or "")
            prev = previous.get(pid, {})
            if not prev:
                pid = new_custom_id()
            if pid in seen:
                raise ValueError("Duplicate custom OAuth provider.")
            seen.add(pid)
            name = str(raw.get("name") or "").strip()[:40]
            if len(name) < 2:
                if raw.get("enabled"):
                    raise ValueError("Give each enabled custom OAuth provider a name.")
                continue
            secret = str(raw.get("client_secret") or "").strip()
            if raw.get("clear_secret"):
                secret = ""
            elif not secret:
                secret = str(prev.get("client_secret") or "")
            staged.append(
                {
                    "id": pid,
                    "name": name,
                    "enabled": bool(raw.get("enabled")),
                    "client_id": str(raw.get("client_id", prev.get("client_id")) or "").strip(),
                    "client_secret": secret,
                    **{key: str(raw.get(key, prev.get(key)) or "").strip() for key in CUSTOM_IDENTITY_FIELDS[1:]},
                    "token_auth_method": str(raw.get("token_auth_method", prev.get("token_auth_method"))
                                             or "client_secret_post"),
                    "scopes": str(raw.get("scopes", prev.get("scopes")) or "openid email profile").strip(),
                    "icon_url": str(raw.get("icon_url") or prev.get("icon_url") or ""),
                }
            )
        custom = _clean_custom(staged)
        for item in custom:
            prev = previous.get(item["id"], {})
            if item["enabled"]:
                custom_endpoints(item)
                if any(item.get(key) != prev.get(key) for key in (*CUSTOM_IDENTITY_FIELDS, "scopes")):
                    item["identity_namespace"] = secrets.token_hex(16)
                else:
                    item["identity_namespace"] = prev.get("identity_namespace") or secrets.token_hex(16)
                if problem := custom_config_error(item):
                    raise ValueError(problem)
            else:
                # An operator must be able to disable an existing bad configuration.
                # New or changed nonempty endpoints never accept insecure URLs.
                for field in CUSTOM_IDENTITY_FIELDS[1:]:
                    value = item[field]
                    if value and value != prev.get(field):
                        custom_endpoint(value, field)
                if all(item.get(key) == prev.get(key) for key in (*CUSTOM_IDENTITY_FIELDS, "scopes")):
                    item["identity_namespace"] = prev.get("identity_namespace", "")
        updated["oauth"]["custom"] = custom
    return updated


def public_providers(config: dict[str, Any]) -> dict[str, Any]:
    smtp = config["smtp"]
    return {
        "github": bool(config["oauth"]["github"]["enabled"] and config["oauth"]["github"]["client_id"]),
        "google": bool(config["oauth"]["google"]["enabled"] and config["oauth"]["google"]["client_id"]),
        "passkey": True,
        "email_verification": bool(smtp["enabled"] and smtp["require_verification"]),
        "password_reset": bool(smtp["enabled"] and smtp.get("allow_password_reset")),
        "custom": [
            {"id": item["id"], "name": item["name"], "has_icon": bool(item.get("icon_url"))}
            for item in config["oauth"].get("custom") or []
            if item.get("enabled") and not custom_config_error(item)
        ],
    }


def sign_state(secret: str, payload: dict[str, Any]) -> str:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    from deltarag.webauthn import b64url_encode

    return b64url_encode(body) + "." + sig


def read_state(secret: str, token: str) -> dict[str, Any]:
    from deltarag.webauthn import b64url_decode

    try:
        encoded, sig = token.split(".", 1)
        body = b64url_decode(encoded)
    except Exception as exc:
        raise ValueError("OAuth state is invalid.") from exc
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise ValueError("OAuth state is invalid.")
    payload = json.loads(body.decode("utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("OAuth state is invalid.")
    exp = float(payload.get("exp") or 0)
    if exp < _now().timestamp():
        raise ValueError("OAuth state has expired. Start the sign-in again.")
    return payload


def find_provider(config: dict[str, Any], provider: str) -> dict[str, Any]:
    if provider in _OAUTH:
        item = dict(config["oauth"][provider])
        item["id"] = provider
        item["name"] = provider.title()
        return item
    for item in config["oauth"].get("custom") or []:
        if item.get("id") == provider:
            return dict(item)
    raise ValueError("Unknown identity provider.")


def provider_ready(config: dict[str, Any], provider: str) -> dict[str, Any]:
    item = find_provider(config, provider)
    label = str(item.get("name") or provider)
    if not item.get("enabled") or not item.get("client_id") or not item.get("client_secret"):
        raise ValueError(f"{label} sign-in is not configured.")
    if provider not in _OAUTH and (problem := custom_config_error(item)):
        raise ValueError(problem)
    return item


def authorize_url(
    *,
    provider: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    authorize_endpoint: str = "",
    scopes: str = "",
    nonce: str = "",
    code_challenge: str = "",
) -> str:
    if provider == "github":
        query = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": "read:user user:email",
                "state": state,
                "allow_signup": "true",
            }
        )
        return f"https://github.com/login/oauth/authorize?{query}"
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    if provider == "google":
        return f"https://accounts.google.com/o/oauth2/v2/auth?{query}"
    if not authorize_endpoint:
        raise ValueError("This provider has no authorization URL.")
    endpoint, _, existing = authorize_endpoint.partition("?")
    controlled = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes or "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256" if code_challenge else "",
    }
    query = [(key, value) for key, value in parse_qsl(existing, keep_blank_values=True) if key not in controlled]
    query.extend((key, value) for key, value in controlled.items() if value)
    return f"{endpoint}?{urlencode(query)}"


async def exchange_oauth(
    *,
    provider: str,
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
) -> dict[str, str]:
    if provider not in _OAUTH:
        raise ValueError("Unknown built-in OAuth provider.")
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
        if provider == "github":
            token_res = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
            token_res.raise_for_status()
            access = str(token_res.json().get("access_token") or "")
            if not access:
                raise ValueError("GitHub did not return an access token.")
            headers = {
                "Authorization": f"Bearer {access}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "DeltaRAG",
            }
            user_res = await client.get("https://api.github.com/user", headers=headers)
            user_res.raise_for_status()
            profile = user_res.json()
            email = str(profile.get("email") or "")
            if not email:
                emails = await client.get("https://api.github.com/user/emails", headers=headers)
                emails.raise_for_status()
                rows = emails.json() if isinstance(emails.json(), list) else []
                primary = next((row for row in rows if row.get("primary") and row.get("verified")), None)
                verified = next((row for row in rows if row.get("verified")), None)
                chosen = primary or verified
                email = str(chosen.get("email") or "") if chosen else ""
            if not email:
                raise ValueError("GitHub did not provide a verified email address.")
            return {
                "subject": str(profile.get("id") or ""),
                "email": email.lower(),
                "username": str(profile.get("name") or profile.get("login") or "GitHub user"),
                "avatar_url": str(profile.get("avatar_url") or ""),
            }
        token_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        token_res.raise_for_status()
        access = str(token_res.json().get("access_token") or "")
        if not access:
            raise ValueError("Google did not return an access token.")
        info = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access}"},
        )
        info.raise_for_status()
        profile = info.json()
        if profile.get("email_verified") is False:
            raise ValueError("Google has not verified this email address.")
        email = str(profile.get("email") or "").lower()
        if not email:
            raise ValueError("Google did not provide an email address.")
        return {
            "subject": str(profile.get("sub") or ""),
            "email": email,
            "username": str(profile.get("name") or email.split("@", 1)[0]),
            "avatar_url": str(profile.get("picture") or ""),
        }


def _send_smtp(config: dict[str, Any], *, to: str, subject: str, text: str, html: str) -> None:
    smtp = config["smtp"]
    if not smtp["enabled"] or not smtp["host"] or not smtp["from_address"]:
        raise ValueError("SMTP is not configured.")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"{smtp['from_name']} <{smtp['from_address']}>"
    message["To"] = to
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    security = smtp["security"]
    if security == "ssl":
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(smtp["host"], int(smtp["port"]), context=context, timeout=20) as server:
            if smtp["username"]:
                server.login(smtp["username"], smtp["password"])
            server.send_message(message)
        return
    with smtplib.SMTP(smtp["host"], int(smtp["port"]), timeout=20) as server:
        server.ehlo()
        if security == "starttls":
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        if smtp["username"]:
            server.login(smtp["username"], smtp["password"])
        server.send_message(message)


async def send_email(config: dict[str, Any], *, to: str, subject: str, text: str, html: str) -> None:
    await asyncio.to_thread(_send_smtp, config, to=to, subject=subject, text=text, html=html)


def verification_expiry() -> str:
    return (_now() + timedelta(hours=24)).isoformat()


def invite_expiry() -> str:
    return (_now() + timedelta(days=7)).isoformat()
