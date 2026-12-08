"""The Studio serves the same API-key-scoped tools as the standalone MCP server."""

from __future__ import annotations

import inspect
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from deltarag.engine.api_keys import looks_like_api_key
from deltarag.engine.query_media import MAX_MEDIA_BYTES
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.interfaces.mcp_server import app_service, mcp
from deltarag.interfaces.request_origin import resolve_request_origin
from deltarag.interfaces.request_tenant import RequestTenantMiddleware

_AUTH_HEADERS = {"WWW-Authenticate": 'Bearer realm="DeltaRAG MCP"'}
_MAX_RPC_BYTES = MAX_MEDIA_BYTES * 4 // 3 + 256 * 1024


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
            await JSONResponse({"detail": "A workspace API key is required for MCP."}, status_code=401, headers=_AUTH_HEADERS)(
                scope, receive, send,
            )
            return
        key = await self.service.authenticate_api_key(api_key.strip())
        if key is None:
            await JSONResponse({"detail": "Invalid or revoked API key."}, status_code=401, headers=_AUTH_HEADERS)(scope, receive, send)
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

        if request.method == "POST":
            request = Request(scope, receive)
            body = bytearray()
            try:
                async for chunk in request.stream():
                    if len(body) + len(chunk) > _MAX_RPC_BYTES:
                        await JSONResponse({"detail": "MCP request exceeds the attachment size limit."}, status_code=413)(
                            scope, receive, send,
                        )
                        return
                    body.extend(chunk)
            except ClientDisconnect:
                return
            original_receive = receive
            delivered = False

            async def replay() -> dict:
                nonlocal delivered
                if delivered:
                    return await original_receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            receive = replay
        binding = app_service.set(self.service)
        try:
            await self.app(scope, receive, send)
        finally:
            app_service.reset(binding)
from deltarag.config import DeltaRAGConfig


def create_standalone_http_app(config: DeltaRAGConfig) -> Starlette:
    service = DeltaRAGService(config)
    endpoint = McpHttpEndpoint(service)

    @asynccontextmanager
    async def lifespan(_app):
        await service.start()
        try:
            async with endpoint.app.router.lifespan_context(endpoint.app):
                yield
        finally:
            await service.stop()

    app = Starlette(routes=[Route("/mcp", endpoint), Route("/mcp/", endpoint)], lifespan=lifespan)
    app.add_middleware(RequestTenantMiddleware)
    return app
