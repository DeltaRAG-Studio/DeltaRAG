"""The Studio serves the same API-key-scoped tools as the standalone MCP server."""

from __future__ import annotations

import inspect
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from deltarag.engine.api_keys import looks_like_api_key
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.interfaces.mcp_server import app_service, mcp
from deltarag.interfaces.request_origin import resolve_request_origin


class McpHttpEndpoint:
    def __init__(self, service: DeltaRAGService) -> None:
        self.service = service
        # The public host is resolved per request below; the SDK's default host
        # allowlist only covers loopback addresses.
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        if "host" in inspect.signature(mcp.streamable_http_app).parameters:
            self.app = mcp.streamable_http_app(stateless_http=True, transport_security=security)
        else:
            mcp.settings.stateless_http = True
            mcp.settings.transport_security = security
            self.app = mcp.streamable_http_app()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        authorization = request.headers.get("authorization", "")
        scheme, _, api_key = authorization.partition(" ")
        if scheme.lower() != "bearer" or not looks_like_api_key(api_key.strip()):
            await JSONResponse({"detail": "A workspace API key is required for MCP."}, status_code=401)(
                scope, receive, send,
            )
            return
        key = await self.service.authenticate_api_key(api_key.strip())
        if key is None:
            await JSONResponse({"detail": "Invalid or revoked API key."}, status_code=401)(scope, receive, send)
            return
        hold = await self.service.rbac.block_for_api_key(key)
        if hold:
            await JSONResponse({"detail": hold}, status_code=403)(scope, receive, send)
            return
        if origin := request.headers.get("origin"):
            identity = await load_identity(self.service.storage)
            public_url = urlsplit(resolve_request_origin(
                request, configured_base_url=identity["public_base_url"],
                trusted_proxy_ips=self.service.cfg.server.trusted_proxy_ips,
            ))
            try:
                incoming = urlsplit(origin)
                match = (
                    incoming.scheme == public_url.scheme and incoming.hostname == public_url.hostname
                    and (incoming.port or (443 if incoming.scheme == "https" else 80))
                    == (public_url.port or (443 if public_url.scheme == "https" else 80))
                )
            except ValueError:
                match = False
            if not match:
                await JSONResponse({"detail": "MCP origin is not allowed."}, status_code=403)(scope, receive, send)
                return

        binding = app_service.set(self.service)
        try:
            await self.app(scope, receive, send)
        finally:
            app_service.reset(binding)
