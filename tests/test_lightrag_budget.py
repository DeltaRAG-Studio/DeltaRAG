import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))

from exp5_delta import CHAT_ENDPOINT, NATIVE_ENDPOINT
from exp5_meter import EMBED, LLM, RATES, RERANK
from lightrag_budget import (
    CHAT_ENDPOINT as DRY_CHAT,
)
from lightrag_budget import (
    EMBED as DRY_EMBED,
)
from lightrag_budget import (
    ENABLE_THINKING,
    TEMPERATURE,
    cny_from_tokens,
    llm_budget,
    redact,
    side_cny,
)
from lightrag_budget import (
    LLM as DRY_LLM,
)
from lightrag_budget import (
    NATIVE_ENDPOINT as DRY_NATIVE,
)
from lightrag_budget import (
    RERANK as DRY_RERANK,
)


def test_dry_run_uses_the_exp5_models_and_endpoints():
    assert (DRY_LLM, DRY_EMBED, DRY_RERANK) == (LLM, EMBED, RERANK)
    assert (DRY_CHAT, DRY_NATIVE) == (CHAT_ENDPOINT, NATIVE_ENDPOINT)
    assert (TEMPERATURE, ENABLE_THINKING) == (0, False)
    assert RATES[LLM] == (2.0, 8.0)


def test_budget_prices_a_million_tokens_at_the_exp5_card():
    prompt, completion = RATES[LLM]
    assert cny_from_tokens(
        1_000_000, 250_000, prompt_per_million=prompt, completion_per_million=completion,
    ) == 4.0
    budget = llm_budget(1.0)
    budget.add(400_000, 0)
    assert budget.cny == 0.8
    assert not budget.exceeded()
    budget.add(200_000, 0)
    assert budget.exceeded()
    assert side_cny(EMBED, 1_000_000) == RATES[EMBED][0]


def test_runner_does_not_embed_a_secret_or_the_amd_endpoint():
    source = (ROOT / "benchmarks/run_lightrag_dry.py").read_text()
    assert "rc-" not in source
    assert "developer.amd.com" not in source
    assert "AMD_API_KEY" not in source
    assert redact("Bearer secret-value", ["secret-value"]) == "Bearer <redacted>"
