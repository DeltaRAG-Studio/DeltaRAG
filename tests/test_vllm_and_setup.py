from __future__ import annotations

import pytest

from deltarag.config import EmbeddingModelConfig
from deltarag.engine.chat_engine import _parse_sse_line
from deltarag.providers.base import ModalInput
from deltarag.providers.vllm import VLLMMultimodalEmbedder
from deltarag.setup_cli import HostFacts, render_config, vllm_launch_plan


def _host(accelerator: str) -> HostFacts:
    return HostFacts(
        system="Darwin" if accelerator == "apple" else "Linux",
        machine="arm64" if accelerator == "apple" else "x86_64",
        accelerator=accelerator,
        disk_free_gb=40,
        docker=True,
        uv=True,
        pnpm=True,
        nvidia_smi=accelerator == "nvidia",
    )


def test_vllm_chat_embedding_payload_matches_official_contract() -> None:
    cfg = EmbeddingModelConfig(
        provider="vllm",
        model="Qwen/Qwen3-VL-Embedding-2B",
        base_url="http://127.0.0.1:8001/v1",
        dimensions=4,
        supports_vision=True,
    )
    emb = VLLMMultimodalEmbedder(cfg)
    payload = emb._chat_embedding_payload(ModalInput(text="policy clause"))
    assert payload["continue_final_message"] is True
    assert payload["add_special_tokens"] is True
    assert [m["role"] for m in payload["messages"]] == ["system", "user", "assistant"]
    user = payload["messages"][1]["content"]
    assert user[-1]["text"] == "policy clause"


@pytest.mark.asyncio
async def test_vllm_embed_falls_back_to_text_input_on_422() -> None:
    cfg = EmbeddingModelConfig(
        provider="vllm",
        model="mlx-community/Qwen3-Embedding-0.6B-8bit",
        base_url="http://127.0.0.1:8001/v1",
        dimensions=4,
        supports_vision=False,
    )
    emb = VLLMMultimodalEmbedder(cfg)
    calls: list[dict] = []

    class _Resp:
        def __init__(self, status: int, body: dict) -> None:
            self.status_code = status
            self._body = body

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise AssertionError("fallback should have succeeded")

        def json(self) -> dict:
            return self._body

    async def _post(url: str, headers: dict | None = None, json: dict | None = None) -> _Resp:
        calls.append({"url": url, "json": json or {}})
        if len(calls) == 1:
            return _Resp(422, {})
        return _Resp(200, {"data": [{"embedding": [0.5, 0.5, 0.5, 0.5]}]})

    emb._client.post = _post  # type: ignore[method-assign]
    vec = await emb.embed_items([ModalInput(text="hello metal")])
    await emb.close()

    assert calls[0]["json"]["messages"][1]["content"][0]["text"] == "hello metal"
    assert calls[1]["json"]["input"] == "hello metal"
    assert len(vec[0]) == 4
    assert calls[0]["url"].endswith("/v1/embeddings")


def test_enterprise_config_uses_postgres_and_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_PORT", raising=False)
    monkeypatch.delenv("REDIS_PORT", raising=False)
    cfg = render_config("enterprise", _host("apple"))
    assert cfg["storage"]["backend"] == "postgres"
    assert cfg["storage"]["cache_backend"] == "redis"
    assert cfg["storage"]["postgres_dsn"].endswith(":15432/deltarag")
    assert cfg["storage"]["redis_url"].endswith(":16379/0")
    assert cfg["models"]["embedding"]["provider"] == "mock"


def test_apple_vllm_profile_keeps_mock_embeddings_and_points_chat_at_metal() -> None:
    cfg = render_config("vllm", _host("apple"))
    assert cfg["models"]["embedding"]["provider"] == "mock"
    assert cfg["models"]["reranker"]["provider"] == "none"
    assert cfg["models"]["llm"]["provider"] == "vllm"
    assert cfg["models"]["llm"]["base_url"] == "http://127.0.0.1:8003/v1"


def test_nvidia_vllm_profile_points_at_three_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("VLLM_EMBED_PORT", "VLLM_RERANK_PORT", "VLLM_LLM_PORT"):
        monkeypatch.delenv(variable, raising=False)
    cfg = render_config("vllm", _host("nvidia"))
    assert cfg["models"]["embedding"]["model"] == "Qwen/Qwen3-VL-Embedding-2B"
    assert cfg["models"]["embedding"]["base_url"].endswith(":18001/v1")
    assert cfg["models"]["reranker"]["base_url"].endswith(":18002/v1")
    assert cfg["models"]["llm"]["base_url"].endswith(":18003/v1")
    plan = vllm_launch_plan(_host("nvidia"))
    assert any("docker compose --profile vllm" in line for line in plan)
    assert plan[1:] == [
        f"curl -sf http://127.0.0.1:{port}/v1/models" for port in (18001, 18002, 18003)
    ]


def test_apple_launch_plan_does_not_pull_cuda_image() -> None:
    plan = vllm_launch_plan(_host("apple"))
    assert all("vllm/vllm-openai" not in line for line in plan)
    assert any("vllm-metal" in line for line in plan)
    assert any("--port 8003" in line for line in plan)


@pytest.mark.asyncio
async def test_chat_parser_accepts_non_streaming_json_body() -> None:
    raw = (
        '{"choices":[{"message":{"role":"assistant","content":"pong"},'
        '"finish_reason":"stop"}]}'
    )
    events = [ev async for ev in _parse_sse_line(raw, {})]
    assert events == [{"kind": "content", "text": "pong"}]
