"""HTTP client options for model servers on the local network or Docker host."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Any

import httpx

from deltarag.engine.public_transport import PublicHttpsTransport

DOCKER_HOST = "host.docker.internal"


def is_running_in_docker() -> bool:
    return os.getenv("DELTARAG_IN_DOCKER") == "1" or Path("/.dockerenv").is_file()


def is_local_or_private_url(url: str) -> bool:
    host = httpx.URL(url).host.lower().rstrip(".")
    if host in {"localhost.localdomain", DOCKER_HOST} or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Compose and other local resolvers commonly use single-label service names.
        return bool(host) and "." not in host and ":" not in host
    return address.is_private or address.is_loopback or address.is_link_local


def candidate_base_urls_for_runtime(base_url: str, allow_local: bool = True) -> tuple[str, ...]:
    if allow_local and is_running_in_docker():
        url = httpx.URL(base_url)
        if url.host.lower().rstrip(".") in {"localhost", "127.0.0.1", "::1"}:
            return base_url, str(url.copy_with(host=DOCKER_HOST))
    return (base_url,)


class _DockerHostFallbackTransport(httpx.AsyncHTTPTransport):
    def __init__(self) -> None:
        super().__init__(trust_env=False)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return await super().handle_async_request(request)
        except httpx.ConnectError:
            urls = candidate_base_urls_for_runtime(str(request.url))
            if len(urls) == 1:
                raise

        fallback_url = httpx.URL(urls[1])
        headers = request.headers.copy()
        headers["Host"] = fallback_url.netloc.decode("ascii")
        fallback = httpx.Request(
            request.method, fallback_url, headers=headers, stream=request.stream,
            extensions=request.extensions,
        )
        try:
            return await super().handle_async_request(fallback)
        except httpx.ConnectError as exc:
            raise httpx.ConnectError(
                f"Cannot connect to {request.url.netloc.decode('ascii')} or "
                f"{fallback_url.netloc.decode('ascii')}. Check Docker host-gateway access and "
                "bind the host model server to a reachable interface "
                "(vLLM: --host 0.0.0.0, Ollama: OLLAMA_HOST=0.0.0.0:11434).",
                request=request,
            ) from exc


def runtime_model_http_options(base_url: str, *, allow_local: bool = True) -> dict[str, Any]:
    if not allow_local:
        return {"transport": PublicHttpsTransport(provider_endpoint=True), "trust_env": False}
    options: dict[str, Any] = {"trust_env": not is_local_or_private_url(base_url)}
    if len(candidate_base_urls_for_runtime(base_url, allow_local)) > 1:
        options["transport"] = _DockerHostFallbackTransport()
    return options


def runtime_model_client(
    base_url: str, *, timeout: float, allow_local: bool = True,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, **runtime_model_http_options(base_url, allow_local=allow_local))
