"""Measure model requests at the call site and use provider counts when available."""

from __future__ import annotations

from collections.abc import Awaitable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from deltarag.engine.usage import UsageRecorder, estimate_tokens, usage_actor
from deltarag.token_counts import reported_model_usage

if TYPE_CHECKING:
    from deltarag.providers.base import ModalInput

_T = TypeVar("_T")


@dataclass(frozen=True)
class ModelUsageScope:
    recorder: UsageRecorder
    tenant_id: str
    collection: str
    user_id: str
    benchmark: bool = False


_scope: ContextVar[ModelUsageScope | None] = ContextVar("model_usage_scope", default=None)


@contextmanager
def model_usage_scope(
    recorder: UsageRecorder, tenant_id: str, collection: str = "", *,
    user_id: str | None = None, benchmark: bool = False,
) -> Iterator[None]:
    parent = _scope.get()
    if parent and parent.benchmark and tenant_id == "__benchmark__":
        yield
        return
    token = _scope.set(ModelUsageScope(
        recorder, tenant_id, collection, usage_actor(tenant_id) if user_id is None else user_id, benchmark,
    ))
    try:
        yield
    finally:
        _scope.reset(token)


def current_model_usage() -> ModelUsageScope | None:
    return _scope.get()


def estimate_modal_tokens(items: list[ModalInput]) -> int:
    return sum(estimate_tokens(item.text) + (1024 if item.image_bytes else 0) for item in items)


async def measure_model_call(
    request: Awaitable[_T], model: Any, source: str, items: list[ModalInput]
) -> _T:
    scope = _scope.get()
    if scope is None or model.provider_name == "none":
        return await request
    reported: list[tuple[int | None, int | None]] = []
    token = reported_model_usage.set(reported)
    completed = False
    try:
        response = await request
        completed = True
        return response
    finally:
        reported_model_usage.reset(token)
        if completed or reported:
            exact = bool(reported) and all(prompt is not None for prompt, _ in reported)
            await scope.recorder.record(
                source=f"benchmark.{source}" if scope.benchmark else source,
                provider=model.provider_name,
                model=model.model_name,
                tenant_id=scope.tenant_id,
                user_id=scope.user_id,
                collection=scope.collection,
                prompt_tokens=sum(prompt or 0 for prompt, _ in reported) if exact else estimate_modal_tokens(items),
                output_tokens=sum(output or 0 for _, output in reported),
                estimated=not exact,
            )
