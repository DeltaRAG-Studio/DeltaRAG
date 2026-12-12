"""Trust boundaries for platform-configured OAuth providers and browser flows."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus

import httpx
import jwt

from deltarag.engine.web_fetch import public_addresses, public_url
from deltarag.storage.base import StorageBackend
from deltarag.webauthn import b64url_encode

OAUTH_FLOW_TTL_SECONDS = 600
OAUTH_EXCHANGE_TIMEOUT_SECONDS = 15
OAUTH_EXCHANGE_SLOTS = 8
CUSTOM_IDENTITY_FIELDS = ("client_id", "authorize_url", "token_url", "userinfo_url", "issuer", "jwks_url")
_TOKEN_AUTH_METHODS = {"client_secret_post", "client_secret_basic"}
_RESPONSE_BYTES = 256 * 1024
_FLOWS_PER_BUCKET = 96
_FLOWS_PER_SOURCE = 16
_STATE = re.compile(r"[0-9a-f]{32}")
_BROWSER = re.compile(r"[A-Za-z0-9_-]{43}")
_JWT_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"})


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def valid_browser_token(value: str) -> bool:
    return _BROWSER.fullmatch(value) is not None


def flow_source(peer: str) -> str:
    try:
        address = ipaddress.ip_address(peer)
        if isinstance(address, ipaddress.IPv6Address):
            peer = str(address.ipv4_mapped or ipaddress.ip_network((address, 64), strict=False))
        else:
            peer = str(address)
    except ValueError:
        pass
    return digest(peer)


def new_oauth_state(peer: str) -> tuple[str, str]:
    source = flow_source(peer)
    # Every flow from a source goes through the same CAS; the remaining 124 bits are random.
    return source[0] + secrets.token_hex(16)[1:], source


def pkce_challenge(verifier: str) -> str:
    return b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


def provider_revision(item: dict[str, Any]) -> str:
    return digest(json.dumps(
        {field: item.get(field) for field in (
            "id", *CUSTOM_IDENTITY_FIELDS, "identity_namespace",
            "client_secret", "scopes", "token_auth_method",
        )},
        sort_keys=True,
    ))


async def update_oauth_flow(
    storage: StorageBackend,
    state: str,
    *,
    flow: dict[str, Any] | None = None,
    binding: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Reserve or atomically consume one browser-bound flow on either store."""
    if not _STATE.fullmatch(state):
        return None
    key = f"platform_oauth_flows:{state[0]}"
    for _ in range(8):
        row = await storage.get_setting(key)
        saved, version = row if row else ({}, None)
        now = int(datetime.now(UTC).timestamp())
        current = {
            token: item for token, item in saved.items()
            if isinstance(item, dict) and isinstance(item.get("expires"), int)
            and item["expires"] > now
        }
        if flow is not None:
            if state in current or len(current) >= _FLOWS_PER_BUCKET or sum(
                item.get("source") == flow["source"] for item in current.values()
            ) >= _FLOWS_PER_SOURCE:
                return None
            item = current[state] = flow
        else:
            pending = current.get(state)
            if not pending or not binding or any(
                not hmac.compare_digest(str(pending.get(field, "")).encode(), value.encode())
                for field, value in binding.items()
            ):
                return None
            item = current.pop(state)
        if await storage.compare_and_put_setting(key, current, version):
            return item
    return None


def custom_endpoint(raw: str, field: str) -> httpx.URL:
    try:
        if not raw or raw != raw.strip() or len(raw) > 2048 or any(
            ch.isspace() or ord(ch) < 32 or ch in {"#", "\\"} for ch in raw
        ):
            raise ValueError
        url = public_url(raw, standard_ports_only=False)
        if url.scheme != "https" or "@" in raw.split("/", 3)[2] or (
            field == "issuer" and "?" in raw
        ):
            raise ValueError
        return url
    except (ValueError, IndexError, httpx.InvalidURL) as exc:
        raise ValueError(f"Custom OAuth {field} must be an HTTPS URL on a public host.") from exc


def custom_endpoints(item: dict[str, Any]) -> dict[str, httpx.URL]:
    fields = ["authorize_url", "token_url", "userinfo_url"]
    oidc = "openid" in item["scopes"].split()
    if oidc:
        fields += ["issuer", "jwks_url"]
    elif item.get("issuer") or item.get("jwks_url"):
        raise ValueError("Custom OIDC providers must request the openid scope.")
    if item.get("token_auth_method") not in _TOKEN_AUTH_METHODS:
        raise ValueError("Choose a supported custom OAuth client authentication method.")
    return {name: custom_endpoint(item.get(name, ""), name) for name in fields}


def custom_config_error(item: dict[str, Any]) -> str:
    if not item.get("client_id") or not item.get("client_secret"):
        return "Enter the custom OAuth client ID and secret."
    try:
        custom_endpoints(item)
    except ValueError as exc:
        return str(exc)
    if not item.get("identity_namespace"):
        return "Review and save this legacy provider, then re-link existing accounts."
    return ""


async def validate_custom_destinations(item: dict[str, Any]) -> None:
    urls = custom_endpoints(item)
    # The issuer is compared as a claim, never fetched as a URL.
    by_host = {(url.host, url.port): url for key, url in urls.items() if key != "issuer"}
    try:
        async with asyncio.timeout(5):
            await asyncio.gather(*(public_addresses(url) for url in by_host.values()))
    except (ValueError, OSError, TimeoutError, httpx.HTTPError) as exc:
        raise ValueError("Custom OAuth endpoints must resolve only to public addresses.") from exc


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    url: httpx.URL,
    *,
    data: dict[str, str] | None = None,
    auth: httpx.BasicAuth | None = None,
    access_token: str = "",
) -> dict[str, Any]:
    # Pin the validated address for the connection while checking the certificate against
    # the registered host. Do not allow redirects, environment proxies or connection reuse.
    try:
        addresses = await public_addresses(url)
    except (ValueError, OSError, httpx.HTTPError) as exc:
        raise ValueError("A custom OAuth endpoint could not be validated.") from exc
    headers = {"Host": url.netloc.decode(), "Accept": "application/json", "Accept-Encoding": "identity"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"

    response = None
    for address in addresses[:4]:
        req = client.build_request(
            method, url.copy_with(host=address), data=data, headers=headers,
            extensions={"sni_hostname": url.raw_host.decode()},
        )
        try:
            if auth is None:
                response = await client.send(req, stream=True, follow_redirects=False)
            else:
                response = await client.send(req, auth=auth, stream=True, follow_redirects=False)
            break
        except httpx.ConnectError:
            continue
    if response is None:
        raise ValueError("A custom OAuth endpoint could not be reached.")
    try:
        if not response.is_success or response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("A custom OAuth endpoint returned an unsuccessful response.")
        body = bytearray()
        async for chunk in response.aiter_raw():
            if len(chunk) > _RESPONSE_BYTES - len(body):
                raise ValueError("A custom OAuth endpoint returned an oversized response.")
            body.extend(chunk)
        try:
            parsed = json.loads(body)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise ValueError("A custom OAuth endpoint did not return valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise TypeError("A custom OAuth endpoint did not return a JSON object.")
        return parsed
    finally:
        await response.aclose()


def _verified_claims(
    token: str, jwks: dict[str, Any], *, issuer: str, client_id: str, nonce: str,
) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg")
        kid = header.get("kid")
        if not isinstance(alg, str) or alg not in _JWT_ALGORITHMS or (
            kid is not None and (not isinstance(kid, str) or not kid)
        ):
            raise ValueError
        keys = jwks.get("keys")
        if not isinstance(keys, list) or len(keys) > 100:
            raise ValueError
        matches = [
            key for key in keys if isinstance(key, dict)
            and key.get("kty") == ("EC" if alg.startswith("ES") else "RSA")
            and key.get("use", "sig") == "sig"
            and key.get("alg", alg) == alg
            and ("key_ops" not in key or (
                isinstance(key["key_ops"], list) and "verify" in key["key_ops"]
            ))
            and (kid is None or key.get("kid") == kid)
        ]
        if len(matches) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(matches[0], algorithm=alg)
        claims = jwt.decode(
            token, key=key, algorithms=[alg], audience=client_id, issuer=issuer,
            options={"require": ["iss", "sub", "aud", "exp", "iat", "nonce"]},
            leeway=30,
        )
        aud = claims["aud"]
        if (
            claims["nonce"] != nonce
            or not isinstance(claims["sub"], str)
            or not re.fullmatch(r"[\x21-\x7e]{1,255}", claims["sub"])
            or (isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != client_id)
            or ("azp" in claims and claims["azp"] != client_id)
        ):
            raise ValueError
        return claims
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("The custom provider did not return a valid ID token.") from exc


def _custom_oauth_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=5.0, trust_env=False, limits=httpx.Limits(max_keepalive_connections=0),
    )


async def exchange_custom_oauth(
    item: dict[str, Any], *, code: str, redirect_uri: str, nonce: str, verifier: str,
) -> dict[str, Any]:
    urls = custom_endpoints(item)
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "code_verifier": verifier}
    auth = None
    if item["token_auth_method"] == "client_secret_basic":
        auth = httpx.BasicAuth(quote_plus(item["client_id"]), quote_plus(item["client_secret"]))
    else:
        data.update(client_id=item["client_id"], client_secret=item["client_secret"])
    async with _custom_oauth_client() as client:
        tokens = await _request_json(client, "POST", urls["token_url"], data=data, auth=auth)
        access = tokens.get("access_token")
        if not isinstance(access, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", access):
            raise ValueError("The custom provider did not return a usable access token.")
        claims = {}
        if "issuer" in urls:
            id_token = tokens.get("id_token")
            if not isinstance(id_token, str) or len(id_token) > 32_768:
                raise ValueError("The custom provider did not return an ID token.")
            jwks = await _request_json(client, "GET", urls["jwks_url"])
            claims = _verified_claims(id_token, jwks, issuer=item["issuer"], client_id=item["client_id"], nonce=nonce)
        profile = await _request_json(client, "GET", urls["userinfo_url"], access_token=access)
    if claims:
        subject = claims["sub"]
        if profile.get("sub") != subject:
            raise ValueError("The custom provider returned inconsistent identity subjects.")
    else:
        subject = profile.get("sub")
        if subject is None:
            identifier = profile.get("id")
            subject = str(identifier) if type(identifier) is int else identifier
        if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
            raise ValueError("The custom provider must return a stable account identifier.")

    address = profile.get("email")
    if address is None and not claims:
        address = profile.get("mail")
    verified_address = profile.get("email_verified") is True and address is not None
    if (
        claims and not verified_address and profile.get("email_verified") is not False
        and (address is None or address == claims.get("email"))
    ):
        address = claims.get("email")
        verified_address = claims.get("email_verified") is True
    email = address.strip().lower() if isinstance(address, str) and "@" in address and len(address) <= 254 else ""
    return {
        "subject": "v2:" + digest(json.dumps([item["identity_namespace"], item.get("issuer", ""), subject])),
        "email": email,
        "email_verified": bool(email and verified_address),
        "username": str(profile.get("name") or profile.get("preferred_username") or email.split("@", 1)[0])[:80],
        "avatar_url": str(profile.get("picture") or profile.get("avatar_url") or "")[:300],
    }
