"""Token budget for the LightRAG dry run.

Rates are the Exp 5 DashScope pins. The AMD deployment of a similarly named
DeepSeek model is a different serving stack, so it is not a valid substitute
when the comparison is meant to isolate the framework.
"""

from __future__ import annotations

from exp5_meter import EMBED, LLM, PRICE_SOURCE, RATES, RERANK

CHAT_ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"
NATIVE_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1"
EMBED_DIM = 1024
TEMPERATURE = 0
ENABLE_THINKING = False


def cny_from_tokens(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    prompt_per_million: float,
    completion_per_million: float,
) -> float:
    return (
        prompt_tokens * prompt_per_million + completion_tokens * completion_per_million
    ) / 1_000_000


class CallBudget:
    """Stops the next call once catalog CNY reaches the cap. The call that crossed it is kept."""

    def __init__(
        self,
        cap_cny: float,
        *,
        prompt_per_million: float,
        completion_per_million: float,
    ) -> None:
        if cap_cny <= 0:
            raise ValueError("cap_cny must be positive")
        self.cap_cny = cap_cny
        self.prompt_per_million = prompt_per_million
        self.completion_per_million = completion_per_million
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.call_count = 0

    def add(self, prompt_tokens: int, completion_tokens: int) -> None:
        self.prompt_tokens += max(0, int(prompt_tokens))
        self.completion_tokens += max(0, int(completion_tokens))
        self.call_count += 1

    @property
    def cny(self) -> float:
        return cny_from_tokens(
            self.prompt_tokens,
            self.completion_tokens,
            prompt_per_million=self.prompt_per_million,
            completion_per_million=self.completion_per_million,
        )

    def exceeded(self) -> bool:
        return self.cny >= self.cap_cny

    def snapshot(self) -> dict[str, float | int | str]:
        return {
            "model": LLM,
            "call_count": self.call_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "cny": round(self.cny, 6),
            "cap_cny": self.cap_cny,
            "price_source": PRICE_SOURCE,
            "prompt_cny_per_million": self.prompt_per_million,
            "completion_cny_per_million": self.completion_per_million,
        }


def llm_budget(cap_cny: float) -> CallBudget:
    prompt, completion = RATES[LLM]
    return CallBudget(
        cap_cny,
        prompt_per_million=prompt,
        completion_per_million=completion,
    )


def side_cny(model: str, tokens: int) -> float:
    prompt, completion = RATES[model]
    return cny_from_tokens(
        tokens,
        0,
        prompt_per_million=prompt,
        completion_per_million=completion,
    )


def redact(text: str, secrets: list[str]) -> str:
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "<redacted>")
    return cleaned


__all__ = [
    "CHAT_ENDPOINT",
    "EMBED",
    "EMBED_DIM",
    "ENABLE_THINKING",
    "LLM",
    "NATIVE_ENDPOINT",
    "PRICE_SOURCE",
    "RERANK",
    "TEMPERATURE",
    "CallBudget",
    "cny_from_tokens",
    "llm_budget",
    "redact",
    "side_cny",
]
