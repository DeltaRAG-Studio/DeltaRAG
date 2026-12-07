"""Read public URLs through the configured article extraction provider."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
import time
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from deltarag.config import WebFetchConfig
from deltarag.engine.extensions import call_anonymous_exa

MAX_BYTES = 2_000_000
MAX_TEXT = 16_000
SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "svg", "template"}
BREAK_TAGS = {"p", "div", "li", "tr", "br", "article", "section", "h1", "h2", "h3", "h4"}


class PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skipped: list[str] = []
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skipped.append(tag)
        elif tag == "title":
            self.in_title = True
        elif not self.skipped and tag in BREAK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skipped and tag == self.skipped[-1]:
            self.skipped.pop()
        elif tag == "title":
            self.in_title = False
        elif not self.skipped and tag in BREAK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        elif not self.skipped:
            self.parts.append(data)


def public_url(raw: str, *, standard_ports_only: bool = True) -> httpx.URL:
    raw = raw.strip()
    if not raw or len(raw) > 8192 or any(ord(char) < 32 for char in raw):
        raise ValueError("Enter a valid public HTTP(S) URL.")
    url = httpx.URL(raw)
    if url.scheme not in {"http", "https"} or not url.host or url.userinfo:
        raise ValueError("Only HTTP(S) URLs without credentials are supported.")
    if standard_ports_only and url.port not in {None, 80 if url.scheme == "http" else 443}:
        raise ValueError("Only standard HTTP(S) ports are supported.")
    host = url.host.rstrip(".").lower()
    if "." not in host and ":" not in host or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("URL must point to a public host.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not _is_public(str(address)):
        raise ValueError("URL must point to a public IP address.")
    return url.copy_with(fragment=None)


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        # Genuine global unicast only. This also excludes IPv4-mapped and NAT64 addresses.
        return (
            ip.is_global
            and not ip.is_multicast
            and ip in ipaddress.ip_network("2000::/3")
            and ip.sixtofour is None
            and ip.teredo is None
        )
    return ip.is_global and not ip.is_multicast


async def _resolve_proxy_address(host: str, resolver: str) -> list[str]:
    # Ask the operator's HTTPS resolver only for the hostname, never the page URL.
    endpoint = httpx.URL(resolver)
    if endpoint.scheme != "https" or not endpoint.host or endpoint.userinfo:
        raise ValueError("The public DNS resolver must use HTTPS without credentials.")
    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        response = await client.get(
            endpoint, params={"name": host, "type": "A"}, headers={"Accept": "application/dns-json"}
        )
        response.raise_for_status()
        records = response.json().get("Answer") or []
    return [item["data"] for item in records if item.get("type") == 1]


async def public_addresses(url: httpx.URL) -> list[str]:
    host = url.raw_host.decode().strip("[]")
    records = await asyncio.get_running_loop().getaddrinfo(
        host,
        url.port or (443 if url.scheme == "https" else 80),
        type=socket.SOCK_STREAM,
    )
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    resolver = os.getenv("DELTARAG_WEB_FETCH_DOH_URL", "").strip()
    synthetic = ipaddress.ip_network("198.18.0.0/15")
    parsed = [ipaddress.ip_address(address) for address in addresses]
    synthetic_only = bool(parsed) and all(
        (address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped else address)
        in synthetic for address in parsed
    )
    if synthetic_only:
        if not resolver:
            raise ValueError(
                "DNS returned proxy Fake-IP addresses (198.18.0.0/15). Use real DNS for the fetch host "
                "or configure DELTARAG_WEB_FETCH_DOH_URL with a trusted HTTPS resolver."
            )
        addresses = await _resolve_proxy_address(host, resolver)
    if not addresses or not all(_is_public(address) for address in addresses):
        raise ValueError("URL must resolve only to public IP addresses.")
    return addresses


async def _request_public(client: httpx.AsyncClient, url: httpx.URL, addresses: list[str]):
    for index, address in enumerate(addresses):
        request = client.build_request(
            "GET",
            url.copy_with(host=address),
            headers={"Host": url.netloc.decode()},
            extensions={"sni_hostname": url.raw_host.decode().strip("[]")},
        )
        try:
            return await client.send(request, stream=True)
        except httpx.ConnectError:
            if index == len(addresses) - 1:
                raise
    raise ValueError("No public address available.")


async def fetch_builtin(url: httpx.URL, timeout: float) -> tuple[str, str, str]:
    transport = httpx.AsyncHTTPTransport(
        retries=0, limits=httpx.Limits(max_keepalive_connections=0)
    )
    async with httpx.AsyncClient(
        transport=transport,
        timeout=timeout,
        trust_env=False,
        headers={"User-Agent": "DeltaRAG/0.2", "Accept-Encoding": "identity"},
    ) as client:
        for _ in range(6):
            # Connect to the validated address while keeping the original HTTP Host and TLS SNI.
            response = await _request_public(client, url, await public_addresses(url))
            try:
                if response.is_redirect and response.headers.get("location"):
                    url = public_url(str(url.join(response.headers["location"])))
                    continue
                response.raise_for_status()
                media = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if not (media.startswith("text/") or media == "application/xhtml+xml"):
                    raise ValueError("Built-in fetch supports HTML and plain text pages.")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Built-in fetch received an unexpected content encoding.")
                body = bytearray()
                async for chunk in response.aiter_raw(chunk_size=32_768):
                    body.extend(chunk)
                    if len(body) >= MAX_BYTES:
                        break
                text = body[:MAX_BYTES].decode(response.encoding or "utf-8", errors="replace")
                if media not in {"text/html", "application/xhtml+xml"}:
                    return "", text, str(url)
                parser = PageText()
                parser.feed(text)
                title = " ".join("".join(parser.title_parts).split())
                lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
                return title, "\n".join(line for line in lines if line), str(url)
            finally:
                await response.aclose()
    raise ValueError("Too many redirects.")


class InvalidProviderResponse(TypeError):
    """The external provider returned JSON in an unexpected shape."""


def _provider_object(value: object) -> dict:
    if not isinstance(value, dict):
        raise InvalidProviderResponse("The provider returned an invalid response.")
    return value


async def _fetch_provider(cfg: WebFetchConfig, url: httpx.URL) -> tuple[str, str, str]:
    provider = cfg.provider
    if provider == "builtin":
        return await fetch_builtin(url, cfg.timeout_seconds)
    target = str(url)
    key = cfg.resolved_api_key().strip()
    if provider == "exa" and not key:
        content = await call_anonymous_exa(
            "web_fetch_exa",
            {"urls": [target], "maxCharacters": MAX_TEXT},
            timeout=cfg.timeout_seconds,
        )
        return "", content, target

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds, headers=headers) as client:
        if provider == "jina":
            response = await client.get(
                "https://r.jina.ai/" + quote(target, safe=":/"),
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            payload = _provider_object(_provider_object(response.json()).get("data") or {})
            return payload.get("title", ""), payload.get("content", ""), target
        if provider == "firecrawl":
            response = await client.post(
                "https://api.firecrawl.dev/v2/scrape",
                json={"url": target, "formats": ["markdown"], "onlyMainContent": True},
            )
            response.raise_for_status()
            payload = _provider_object(_provider_object(response.json()).get("data") or {})
            return (
                _provider_object(payload.get("metadata") or {}).get("title", ""),
                payload.get("markdown", ""),
                target,
            )
        if provider == "deepseek":
            response = await client.post(
                "https://api.deepseek.com/v1/tools/fetch", json={"url": target}
            )
            response.raise_for_status()
            payload = _provider_object(response.json())
            return payload.get("title", ""), payload.get("content", ""), target
        response = await client.post(
            "https://api.exa.ai/contents",
            json={"ids": [target], "text": {"maxCharacters": MAX_TEXT}},
        )
        response.raise_for_status()
        results = _provider_object(response.json()).get("results") or []
        if not isinstance(results, list):
            raise InvalidProviderResponse("The provider returned invalid results.")
        payload = _provider_object(results[0]) if results else {}
        return payload.get("title", ""), payload.get("text", ""), target


async def _fetch_attempt(cfg: WebFetchConfig, target: httpx.URL) -> dict:
    result = {"provider": cfg.provider}
    try:
        if not cfg.configured():
            raise ValueError("URL fetch is disabled or the selected provider needs an API key.")
        async with asyncio.timeout(cfg.timeout_seconds):
            title, content, url = await _fetch_provider(cfg, target)
        if not isinstance(content, str) or not content.strip():
            raise ValueError("The provider returned no readable text.")
        result.update(
            ok=True,
            url=url,
            title=str(title or "")[:400],
            content=content[:MAX_TEXT],
            truncated=len(content) > MAX_TEXT,
            summary=f"Fetched URL via {cfg.provider}",
        )
    except httpx.HTTPStatusError as exc:
        result.update(ok=False, error=f"{cfg.provider}: HTTP {exc.response.status_code}")
    except TimeoutError:
        result.update(ok=False, error="URL fetch timed out.")
    except (ValueError, OSError, httpx.HTTPError, InvalidProviderResponse) as exc:
        result.update(ok=False, error=str(exc)[:260])
    return result


async def execute_web_fetch(cfg: WebFetchConfig, raw_url: str) -> dict:
    start = time.perf_counter()
    try:
        target = public_url(raw_url)
    except (ValueError, httpx.InvalidURL) as exc:
        result = {"provider": cfg.provider, "ok": False, "error": str(exc)[:260]}
    else:
        result = await _fetch_attempt(cfg, target)
        if not result["ok"] and cfg.fallback_enabled():
            primary_error = result["error"]
            builtin = WebFetchConfig(provider="builtin", timeout_seconds=cfg.timeout_seconds)
            result = await _fetch_attempt(builtin, target)
            result.update(fallback_from=cfg.provider, primary_error=primary_error)
            if result["ok"]:
                result["summary"] = f"Fetched URL via builtin after {cfg.provider} failed."
            else:
                result["error"] = f"External fetch failed ({primary_error}). Built-in fetch failed ({result['error']})."
    result["latency_ms"] = round((time.perf_counter() - start) * 1000.0, 1)
    return result
