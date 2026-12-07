"""Keep validated tenant bindings alive for the full ASGI request or MCP call."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from deltarag.storage.tenant_context import (
    bind_tenant_in_lifetime,
    current_tenant_context,
    unbound_tenant_scope,
)

_active = ContextVar("request_tenant_lifetime_active", default=False)


@contextmanager
def request_tenant_lifetime():
    with unbound_tenant_scope():
        token = _active.set(True)
        try:
            yield
        finally:
            _active.reset(token)


def bind_request_tenant(tenant_id: str) -> None:
    if _active.get() and current_tenant_context().tenant_id != tenant_id:
        bind_tenant_in_lifetime(tenant_id)


class RequestTenantMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            with request_tenant_lifetime():
                await self.app(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def scoped_mcp_call(func):
    @wraps(func)
    async def wrapped(*args, **kwargs):
        with request_tenant_lifetime():
            return await func(*args, **kwargs)

    return wrapped
