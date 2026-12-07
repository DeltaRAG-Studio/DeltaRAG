"""Task-local PostgreSQL tenant and explicit system scopes."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import NamedTuple
from unicodedata import category


class TenantContext(NamedTuple):
    tenant_id: str | None
    bypass: bool
    reason: str


_EMPTY = TenantContext(None, False, "")
_context = ContextVar("postgres_tenant_context", default=_EMPTY)


def current_tenant_context() -> TenantContext:
    return _context.get()


class _TenantBinding:
    def __init__(self, value: TenantContext) -> None:
        self.value = value
        self._token: Token[TenantContext] | None = None

    def __enter__(self) -> None:
        if self._token is not None:
            raise RuntimeError("Tenant binding already entered.")
        self._token = _context.set(self.value)

    def __exit__(self, *_exc) -> None:
        assert self._token is not None
        _context.reset(self._token)
        self._token = None

    async def __aenter__(self) -> None:
        self.__enter__()

    async def __aexit__(self, *_exc) -> None:
        self.__exit__(*_exc)


def _tenant_value(tenant_id: str) -> TenantContext:
    if not tenant_id.strip() or any(category(char) in {"Cc", "Cf", "Cs"} for char in tenant_id):
        raise ValueError("Tenant ID must be non-empty and contain no control characters.")
    return TenantContext(tenant_id, False, "")


def tenant_scope(tenant_id: str) -> _TenantBinding:
    return _TenantBinding(_tenant_value(tenant_id))


def bind_tenant_in_lifetime(tenant_id: str) -> None:
    """Bind inside a request whose outer unbound_tenant_scope owns cleanup."""
    _context.set(_tenant_value(tenant_id))


def system_rls_bypass(reason: str) -> _TenantBinding:
    if not reason.strip():
        raise ValueError("System RLS bypass requires a reason.")
    return _TenantBinding(TenantContext(None, True, reason))


@contextmanager
def unbound_tenant_scope():
    token = _context.set(_EMPTY)
    try:
        yield
    finally:
        _context.reset(token)
