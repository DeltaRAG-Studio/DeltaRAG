"""Resolve public URLs without accepting proxy metadata from untrusted peers."""

from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import urlsplit

from starlette.requests import Request

_PROXY_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))
_HOST = re.compile(r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.)*[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?\.?", re.IGNORECASE)
_SCHEMES = {"http", "https"}


def _authority(value: str, scheme: str = "") -> str:
    if not value or any(char.isspace() or char in "/\\@?#%,;" for char in value):
        return ""
    try:
        parsed = urlsplit(f"//{value}")
        hostname, port = parsed.hostname, parsed.port
        if not hostname or port == 0:
            return ""
        if ":" in hostname:
            ipaddress.IPv6Address(hostname)
            host = f"[{hostname}]"
        elif _HOST.fullmatch(hostname):
            host = hostname
        else:
            return ""
        if value.lower() != host and (port is None or not re.fullmatch(
            re.escape(host) + r":[0-9]+", value, re.IGNORECASE,
        )):
            return ""
        if port is not None and (scheme, port) not in {("https", 443), ("http", 80)}:
            return f"{host}:{port}"
        return host
    except ValueError:
        return ""


def _trusted_peer(request: Request, trusted_proxy_ips: tuple[str, ...]) -> bool:
    peer = request.client.host if request.client else ""
    if peer in trusted_proxy_ips:
        return True
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or any(ip in network for network in _PROXY_NETWORKS)


def _first(value: str) -> str:
    return value.partition(",")[0].strip()


def _forwarded_scheme(request: Request, forwarded: dict[str, str]) -> str:
    for value in (_first(request.headers.get("x-forwarded-proto", "")), forwarded.get("proto", "")):
        if value.lower() in _SCHEMES:
            return value.lower()
    if request.headers.get("x-forwarded-ssl", "").lower() == "on":
        return "https"
    try:
        visitor = json.loads(request.headers.get("cf-visitor", "{}"))
        if isinstance(visitor, dict) and visitor.get("scheme") in ("http", "https"):
            return visitor["scheme"]
    except (ValueError, RecursionError):
        pass
    return ""


def _https_hint(request: Request, host: str) -> bool:
    if not host:
        return False
    for header in ("origin", "referer"):
        try:
            parsed = urlsplit(request.headers.get(header, ""))
            if parsed.scheme == "https" and _authority(parsed.netloc, "https") == host:
                return True
        except ValueError:
            continue
    return False


def resolve_request_origin(
    request: Request, *, configured_base_url: str = "", trusted_proxy_ips: tuple[str, ...] = (),
) -> str:
    configured = configured_base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(configured)
        if (parsed.scheme in _SCHEMES and _authority(parsed.netloc)
                and not parsed.query and not parsed.fragment
                and not any(char.isspace() or ord(char) < 32 for char in configured)):
            return configured
    except ValueError:
        pass

    host = request.headers.get("host", "")
    scheme = ""
    forwarded: dict[str, str] = {}
    trusted_peer = _trusted_peer(request, trusted_proxy_ips)
    if trusted_peer:
        for item in _first(request.headers.get("forwarded", "")).split(";"):
            name, separator, value = item.partition("=")
            if separator:
                forwarded[name.strip().lower()] = value.strip().strip('"')
        scheme = _forwarded_scheme(request, forwarded)
    if not scheme and _https_hint(request, _authority(host, "https")):
        scheme = "https"
    scheme = scheme or request.scope["scheme"]
    if trusted_peer:
        for candidate in (_first(request.headers.get("x-forwarded-host", "")), forwarded.get("host", "")):
            if authority := _authority(candidate, scheme):
                return f"{scheme}://{authority}"
    if authority := _authority(host, scheme):
        return f"{scheme}://{authority}"
    return str(request.base_url).rstrip("/")
