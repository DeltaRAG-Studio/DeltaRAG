"""Shared limits for public retrieval and the in-process corpus-scan fallback."""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from functools import wraps
from typing import ParamSpec, TypeVar

MAX_QUERY_CHARS = 8_000
MAX_QUERY_BYTES = 24_000
MAX_QUERY_TERMS = 512
MAX_SEARCH_JSON_BYTES = 128 * 1024

LEXICAL_TOKEN = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")
POSTGRES_LEXICAL_TOKEN = re.compile(r"[^\W_]+")
_MAX_SEARCHES = 24
_MAX_SEARCHES_PER_WORKSPACE = 6
SCAN_WORKERS = 4

_P = ParamSpec("_P")
_T = TypeVar("_T")
_in_search = ContextVar("deltarag_search_admitted", default=False)


class QueryBudgetError(ValueError):
    """An invalid or over-budget query; the message must not echo input."""


class SearchBusyError(RuntimeError):
    """The process or workspace has no free retrieval capacity."""


def check_query(query: str) -> None:
    # Check characters first, so encoding and tokenization are themselves bounded.
    if len(query) > MAX_QUERY_CHARS:
        raise QueryBudgetError(f"Search text is limited to {MAX_QUERY_CHARS} characters.")
    try:
        utf8_size = len(query.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise QueryBudgetError("Search text must be valid UTF-8.") from exc
    if utf8_size > MAX_QUERY_BYTES:
        raise QueryBudgetError(f"Search text is limited to {MAX_QUERY_BYTES} UTF-8 bytes.")
    for tokenizer, text in ((LEXICAL_TOKEN, query.lower()), (POSTGRES_LEXICAL_TOKEN, query)):
        terms: set[str] = set()
        for match in tokenizer.finditer(text):
            terms.add(match.group().lower())
            if len(terms) > MAX_QUERY_TERMS:
                raise QueryBudgetError(
                    f"Search text is limited to {MAX_QUERY_TERMS} distinct lexical terms."
                )


def postgres_lexical_query(query: str) -> str:
    # Use exactly the terms checked at admission. Quoting preserves literal keywords.
    check_query(query)
    words: dict[str, str] = {}
    for word in POSTGRES_LEXICAL_TOKEN.findall(query):
        words.setdefault(word.lower(), word)
    return " OR ".join(f'"{word}"' for word in words.values())


class _Budget:
    def __init__(self) -> None:
        self.active = 0
        self.workspaces: Counter[str] = Counter()
        self.scans = asyncio.Semaphore(SCAN_WORKERS)


def _budget() -> _Budget:
    loop = asyncio.get_running_loop()
    state = getattr(loop, "_deltarag_read_budget", None)
    if state is None:
        state = _Budget()
        loop._deltarag_read_budget = state
    return state


def limit_searches(fn: Callable[_P, Awaitable[_T]]) -> Callable[_P, Awaitable[_T]]:
    @wraps(fn)
    async def run(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        # Storage imports the shared scorer budget; defer this runtime-only lookup.
        from deltarag.storage.tenant_context import current_tenant_context

        if _in_search.get():  # A routed/federated search is one admitted request.
            return await fn(*args, **kwargs)
        state = _budget()
        workspace = current_tenant_context().tenant_id or ""
        if state.active >= _MAX_SEARCHES or state.workspaces[workspace] >= _MAX_SEARCHES_PER_WORKSPACE:
            raise SearchBusyError("Search capacity is busy. Retry shortly.")
        state.active += 1
        state.workspaces[workspace] += 1
        binding = _in_search.set(True)
        try:
            return await fn(*args, **kwargs)
        finally:
            _in_search.reset(binding)
            state.active -= 1
            state.workspaces[workspace] -= 1
            if not state.workspaces[workspace]:
                del state.workspaces[workspace]

    return run


def bounded_scan(fn: Callable[_P, Awaitable[_T]]) -> Callable[_P, Awaitable[_T]]:
    @wraps(fn)
    async def run(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        slots = _budget().scans
        await slots.acquire()  # A cancelled waiter never starts a scan.

        async def work() -> _T:
            try:
                return await fn(*args, **kwargs)
            finally:
                slots.release()

        task = asyncio.create_task(work())
        # A disconnected caller does not free a slot while a DB scan or CPU worker is still running.
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return await asyncio.shield(task)

    return run
