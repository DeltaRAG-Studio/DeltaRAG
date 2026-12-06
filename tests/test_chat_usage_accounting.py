"""The streaming model and its utility pass use provider counts independently."""

from __future__ import annotations

import json

import httpx
import pytest
from test_usage_api_interop import _make_service

from deltarag.engine.chat_engine import stream_chat_turn


@pytest.mark.asyncio
async def test_exact_stream_and_followup_usage(tmp_path, monkeypatch) -> None:
    service = _make_service(tmp_path)
    service.cfg.models.llm.provider = "ollama"
    service.cfg.models.llm.model = "stub-chat"
    service.cfg.models.llm.default_model = "stub-utility"
    service.cfg.models.llm.base_url = "http://127.0.0.1:11434"
    await service.start()
    try:
        await service.storage.create_conversation(
            conversation_id="conversation", collection_name="default", title="New chat",
            tenant_id="default", owner_user_id="test-user",
        )
        client = httpx.AsyncClient

        def mocked_model(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            if payload.get("stream"):
                assert payload["stream_options"] == {"include_usage": True}
                return httpx.Response(
                    200,
                    text=(
                        'data: {"choices":[{"delta":{"content":"Answer"}}]}\n\n'
                        'data: {"choices":[],"usage":{"prompt_tokens":21,"completion_tokens":5}}\n\n'
                        'data: [DONE]\n\n'
                    ),
                )
            return httpx.Response(
                200, json={
                    "choices": [{"message": {"content": '{"title":"Example","follow_ups":["Why?"]}'}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 9},
                },
            )

        monkeypatch.setattr(
            "deltarag.engine.chat_engine.httpx.AsyncClient",
            lambda **options: client(transport=httpx.MockTransport(mocked_model), **options),
        )
        events = [event async for event in stream_chat_turn(
            service, conversation_id="conversation", collection_name="default",
            user_content="Question", enabled_tools=[],
        )]
        assert events[-1]["type"] == "done"
        assert (await service.storage.get_conversation("conversation"))["title"] == "Example"
        summary = await service.usage_summary("default", user_id="test-user")
        assert summary["estimated_share"] == 0
        assert summary["totals"]["total_tokens"] == 47
        assert {row["source"] for row in summary["by_source"]} == {"chat", "chat.followups"}
    finally:
        await service.stop()
