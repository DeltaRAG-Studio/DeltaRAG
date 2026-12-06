"""Provider token counters without engine dependencies."""

from contextvars import ContextVar
from typing import Any

reported_model_usage: ContextVar[list[tuple[int | None, int | None]] | None] = ContextVar(
    "reported_model_usage", default=None
)


def provider_token_counts(payload: dict[str, Any]) -> tuple[int | None, int | None]:
    reported = payload.get("usage")
    counts = reported if isinstance(reported, dict) else payload

    def count(*keys: str) -> int | None:
        for key in keys:
            value = counts.get(key)
            if type(value) is int and value >= 0:
                return value
        return None

    return (
        count("prompt_tokens", "input_tokens", "prompt_eval_count", "total_tokens"),
        count("completion_tokens", "output_tokens", "eval_count"),
    )


def capture_provider_usage(payload: dict[str, Any]) -> dict[str, Any]:
    collector = reported_model_usage.get()
    if collector is not None:
        collector.append(provider_token_counts(payload))
    return payload
