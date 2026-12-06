"""Token accounting shared by streaming and regular chat requests."""

from __future__ import annotations

import json
from typing import Any

from deltarag.engine.usage import UsageRecorder, estimate_tokens
from deltarag.token_counts import provider_token_counts


def _estimate_prompt(payload: dict[str, Any]) -> int:
    image_count = 0
    messages = []
    for message in payload.get("messages", []):
        content = message.get("content")
        if isinstance(content, list):
            images = [part for part in content if part.get("type") == "image_url"]
            image_count += len(images)
            content = [part for part in content if part.get("type") != "image_url"]
        messages.append({**message, "content": content})
    text = json.dumps([messages, payload.get("tools", [])], ensure_ascii=False)
    return estimate_tokens(text) + image_count * 1024


async def record_chat_usage(
    recorder: UsageRecorder, *, payload: dict[str, Any], reported: dict[str, Any],
    provider: str, source: str, tenant_id: str, user_id: str | None = None,
    output: str = "", ref_id: str = "",
) -> None:
    prompt_tokens, output_tokens = provider_token_counts(reported)
    await recorder.record(
        source=source,
        provider=provider,
        model=str(payload.get("model") or ""),
        tenant_id=tenant_id,
        user_id=user_id,
        ref_id=ref_id,
        prompt_tokens=prompt_tokens if prompt_tokens is not None else _estimate_prompt(payload),
        output_tokens=output_tokens if output_tokens is not None else estimate_tokens(output),
        estimated=prompt_tokens is None or output_tokens is None,
    )
