"""OIDC relying-party protocol for a customer-managed enterprise identity provider."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx
import jwt

from deltarag.engine.web_fetch import public_addresses

MAX_JSON_BYTES = 262_144
HTTP_TIMEOUT = 10.0


class OIDCError(ValueError):
    """An intentionally non-sensitive OIDC error that can be returned to the browser."""


def https_url(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
        if len(value) > 2048 or url.scheme != "https" or not url.host or url.userinfo or "#" in value:
            raise ValueError
        if any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError
        return url
    except (httpx.InvalidURL, ValueError) as exc:
        raise OIDCError("The identity provider must supply valid HTTPS URLs without credentials.") from exc


def validate_issuer(issuer: str) -> str:
    issuer = issuer.strip()
    url = https_url(issuer)
    if "?" in issuer or url.query:
        raise OIDCError("The Issuer URL must not contain a query string.")
    return issuer


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)


async def _json_request(
    endpoint: str, *, form: dict[str, str] | None = None, authorization: str = "",
) -> dict:
    url = https_url(endpoint)
    headers = {"Host": url.netloc.decode(), "Accept": "application/json", "Accept-Encoding": "identity"}
    if authorization:
        headers["Authorization"] = authorization
    try:
        async with asyncio.timeout(HTTP_TIMEOUT), _http_client() as client:
            addresses = await public_addresses(url)
            for index, address in enumerate(addresses):
                try:
                    # Connect to a validated DNS result while preserving the original TLS identity.
                    request = client.build_request(
                        "POST" if form is not None else "GET", url.copy_with(host=address),
                        data=form, headers=headers, extensions={"sni_hostname": url.raw_host.decode()},
                    )
                    response = await client.send(request, stream=True)
                    break
                except httpx.ConnectError:
                    if index == len(addresses) - 1:
                        raise
            else:
                raise OIDCError("No usable address was returned for the identity provider.")
            try:
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise OIDCError("Unexpected encoding in the identity provider response.")
                payload = bytearray()
                async for chunk in response.aiter_raw(chunk_size=16_384):
                    payload.extend(chunk)
                    if len(payload) > MAX_JSON_BYTES:
                        raise OIDCError("The identity provider response is too large.")
            finally:
                await response.aclose()
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise OIDCError("The identity provider did not return a JSON object.")
        return value
    except OIDCError:
        raise
    except (httpx.HTTPError, OSError, ValueError, RecursionError) as exc:
        # Do not return provider bodies, codes, client secrets or certificates to the user.
        raise OIDCError("Could not read a valid response from the configured identity provider.") from exc


@dataclass(frozen=True)
class Provider:
    issuer: str
    authorize: str
    token: str
    jwks: str
    token_auth: str


async def discover(issuer: str, auth_method: str = "auto") -> Provider:
    document = await _json_request(issuer.rstrip("/") + "/.well-known/openid-configuration")
    if document.get("issuer") != issuer:
        raise OIDCError("The discovery issuer does not exactly match the configured Issuer URL.")
    methods = document.get("token_endpoint_auth_methods_supported", ["client_secret_basic"])
    if not isinstance(methods, list):
        raise OIDCError("Invalid token endpoint authentication metadata.")
    supported = [item for item in ("client_secret_basic", "client_secret_post") if item in methods]
    if auth_method == "auto":
        auth = supported[0] if supported else None
    elif auth_method in supported:
        auth = auth_method
    else:
        auth = None
    if not auth:
        raise OIDCError("The IdP must support the selected confidential client authentication method.")
    algorithms = document.get("id_token_signing_alg_values_supported")
    if not isinstance(algorithms, list) or "RS256" not in algorithms:
        raise OIDCError("The IdP must support RS256 ID tokens.")
    pkce = document.get("code_challenge_methods_supported")
    if pkce is not None and (not isinstance(pkce, list) or "S256" not in pkce):
        raise OIDCError("The IdP must support S256 PKCE.")
    endpoints = [document.get(key) for key in ("authorization_endpoint", "token_endpoint", "jwks_uri")]
    if any(not isinstance(endpoint, str) for endpoint in endpoints):
        raise OIDCError("The IdP discovery document is missing a required endpoint.")
    authorize, token, jwks = (str(https_url(endpoint)) for endpoint in endpoints)
    return Provider(issuer, authorize, token, jwks, auth)


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def authorize_url(
    provider: Provider, *, client_id: str, redirect_uri: str, state: str, nonce: str, verifier: str,
    prompt_login: bool = False, scope: str = "openid email", prompt: str = "",
) -> str:
    params = {
        "response_type": "code",
        "response_mode": "query",
        "scope": scope or "openid email",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
        "code_challenge_method": "S256",
    }
    selected_prompt = "login" if prompt_login else prompt
    if selected_prompt:
        params["prompt"] = selected_prompt
    return str(https_url(provider.authorize).copy_merge_params(params))


def _claims(token: str, jwks: dict, *, issuer: str, client_id: str, nonce: str) -> dict:
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            raise OIDCError("The ID token does not use the configured signature algorithm.")
        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise OIDCError("The ID token key identifier is invalid.")
        keys = jwks.get("keys")
        if not isinstance(keys, list):
            raise OIDCError("The IdP returned an invalid signing key set.")
        candidates = [
            key for key in keys
            if isinstance(key, dict) and key.get("kty") == "RSA"
            and key.get("use") in (None, "sig") and key.get("alg") in (None, "RS256")
            and ("key_ops" not in key or isinstance(key["key_ops"], list) and "verify" in key["key_ops"])
            and (kid is None or key.get("kid") == kid)
        ]
        if len(candidates) != 1:
            raise OIDCError("A unique configured signing key was not found.")
        key = jwt.PyJWK.from_dict(candidates[0], algorithm="RS256").key
        if key.key_size < 2048:
            raise OIDCError("The IdP signing key is shorter than 2048 bits.")
        claims = jwt.decode(
            token, key, algorithms=["RS256"], audience=client_id, issuer=issuer, leeway=30,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]},
        )
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise OIDCError("The ID token could not be verified.") from exc
    if claims.get("nonce") != nonce:
        raise OIDCError("The ID token does not match this sign-in attempt.")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255 or not subject.isascii():
        raise OIDCError("The IdP did not return a usable subject identifier.")
    audience = claims["aud"]
    if ("azp" in claims or isinstance(audience, list) and len(audience) > 1) and claims.get("azp") != client_id:
        raise OIDCError("The ID token does not identify this application as the authorized party.")
    return claims


async def exchange(
    provider: Provider, *, client_id: str, client_secret: str, code: str, redirect_uri: str,
    verifier: str, nonce: str,
) -> dict:
    form = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }
    authorization = ""
    if provider.token_auth == "client_secret_basic":
        raw = f"{quote_plus(client_id)}:{quote_plus(client_secret)}".encode("ascii")
        authorization = "Basic " + base64.b64encode(raw).decode("ascii")
    else:
        form.update(client_id=client_id, client_secret=client_secret)
    response = await _json_request(provider.token, form=form, authorization=authorization)
    token = response.get("id_token")
    if not isinstance(token, str) or not 1 <= len(token) <= 32_768:
        raise OIDCError("The identity provider did not return a usable ID token.")
    claims = _claims(
        token, await _json_request(provider.jwks),
        issuer=provider.issuer, client_id=client_id, nonce=nonce,
    )
    if "at_hash" in claims:
        access_token = response.get("access_token")
        if not isinstance(access_token, str) or not access_token.isascii():
            raise OIDCError("The token response did not include the associated access token.")
        if claims["at_hash"] != _b64url(hashlib.sha256(access_token.encode("ascii")).digest()[:16]):
            raise OIDCError("The access token does not match the verified identity.")
    return claims
