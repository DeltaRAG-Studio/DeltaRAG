"""HTTPS calls pinned to an allow-list, with one credential-free redirect hop."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

import httpx

from deltarag.connectors.errors import ProviderFailure

MAX_BYTES = 8_000_000
_MEDIA = re.compile(r"[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+")


def open_client() -> httpx.AsyncClient:
    transport = getattr(open_client, "transport", None)
    options: dict[str, object] = {"timeout": 20.0, "follow_redirects": False, "trust_env": False}
    if transport is not None:
        options["transport"] = transport
    return httpx.AsyncClient(**options)


def _host(url: str) -> tuple[str, httpx.URL]:
    parsed = httpx.URL(url)
    host = (parsed.host or "").rstrip(".").lower()
    if parsed.scheme != "https" or parsed.port not in {None, 443} or parsed.userinfo or not host or ".." in parsed.path:
        raise ProviderFailure("validation")
    return host, parsed


def guard_request(url: str, hosts: set[str]) -> None:
    host, _parsed = _host(url)
    if host not in hosts:
        raise ProviderFailure("validation")


def _raise_status(response: httpx.Response) -> None:
    if response.status_code == 403 and (
        response.headers.get("Retry-After")
        or response.headers.get("X-RateLimit-Remaining") == "0"
    ):
        raise ProviderFailure("provider")
    if response.status_code in {401, 403}:
        raise ProviderFailure("auth")
    if response.status_code == 404:
        raise ProviderFailure("missing")
    if response.status_code >= 400:
        raise ProviderFailure("provider")


async def _bounded(response: httpx.Response) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes(65536):
        size += len(chunk)
        if size > MAX_BYTES:
            raise ProviderFailure("too_large")
        chunks.append(chunk)
    return b"".join(chunks)


async def send_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    hosts: set[str],
    params: dict[str, str] | None = None,
    json_body: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> object:
    guard_request(url, hosts)
    async with client.stream(
        method,
        url,
        headers=headers,
        params=params,
        json=json_body,
        data=form,
        follow_redirects=False,
    ) as response:
        if response.status_code in {301, 302, 303, 307, 308}:
            raise ProviderFailure("redirect")
        _raise_status(response)
        try:
            return json.loads(await _bounded(response))
        except ValueError:
            raise ProviderFailure("provider") from None


async def send_bytes(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    hosts: set[str],
    redirect_ok: Callable[[str], bool] | None = None,
    hop: int = 0,
) -> tuple[bytes, str]:
    guard_request(url, hosts)
    async with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location") or ""
            if hop or redirect_ok is None:
                raise ProviderFailure("redirect")
            try:
                host, parsed = _host(location)
            except ProviderFailure:
                raise ProviderFailure("redirect") from None
            if not redirect_ok(host):
                raise ProviderFailure("redirect")
            forwarded = {
                key: value for key, value in headers.items() if key.lower() != "authorization"
            }
            return await send_bytes(
                client,
                str(parsed),
                headers=forwarded,
                hosts={host},
                redirect_ok=None,
                hop=1,
            )
        _raise_status(response)
        media = (response.headers.get("content-type") or "application/octet-stream").split(";", 1)[
            0
        ]
        media = media.strip().lower()
        if not _MEDIA.fullmatch(media):
            media = "application/octet-stream"
        return await _bounded(response), media


def bearer(token: str) -> dict[str, str]:
    if not token or any(ord(ch) < 32 for ch in token):
        raise ProviderFailure("auth")
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ProviderFailure("provider")
    return value
