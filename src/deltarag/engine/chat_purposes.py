"""Independent chat utility configuration with shared requests for identical models."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal

import httpx

from deltarag.config import LLMModelConfig
from deltarag.engine.chat_usage import record_chat_usage
from deltarag.engine.public_transport import public_http_options
from deltarag.providers.ollama import ollama_base_url

if TYPE_CHECKING:
    from deltarag.engine.resource_scopes import EffectiveSettings
    from deltarag.engine.service import DeltaRAGService

Purpose = Literal["title", "follow_ups"]
PurposeResult = str | list[str]

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_TITLE_PREFIX_RE = re.compile(r"^(?:title|标题|对话标题)\s*[:：\-]\s*", re.IGNORECASE)
_LIST_PREFIX_RE = re.compile(r"^(?:[-*•·]|\d+[.)、])\s*")


def _strip_reasoning_and_fences(raw: str) -> str:
    text = _THINK_BLOCK_RE.sub("", raw or "")
    text = _THINK_OPEN_RE.sub("", text).strip()
    fence = _FENCE_RE.search(text)
    if fence:
        inner = fence.group(1).strip()
        if inner:
            text = inner
    return text.strip()


def _extract_json_objects(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    idx = 0
    length = len(text)
    while idx < length:
        brace = text.find("{", idx)
        if brace < 0:
            break
        try:
            obj, end = decoder.raw_decode(text, brace)
        except ValueError:
            idx = brace + 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        idx = max(end, brace + 1)
    return found


def _clean_title(raw: str) -> str:
    cleaned = _TITLE_PREFIX_RE.sub("", raw.strip())
    cleaned = cleaned.strip().strip('"\'“”‘’`「」《》[]')
    cleaned = " ".join(cleaned.split())
    cleaned = cleaned.rstrip("。.,;；!?！？")
    if cleaned.lower() in {"short title", "title", "untitled", "对话标题", "标题"}:
        return ""
    return cleaned[:80]


def _clean_follow_up(raw: str) -> str:
    cleaned = _LIST_PREFIX_RE.sub("", raw.strip())
    cleaned = cleaned.strip().strip('"\'“”‘’`')
    cleaned = " ".join(cleaned.split())
    if cleaned.lower() in {"question", "follow-up question", "follow up"}:
        return ""
    return cleaned[:240]


def _build_system_prompt(batch: list[Purpose]) -> str:
    schema_lines: list[str] = []
    rules: list[str] = []
    if "title" in batch:
        schema_lines.append('  "title": "<concise conversation title>"')
        rules.append(
            '- "title": Summarize the conversation topic into one concise title '
            "(4-12 words in English, or 4-20 characters in Chinese). No quotes, no trailing punctuation, no generic placeholders."
        )
    if "follow_ups" in batch:
        schema_lines.append('  "follow_ups": ["<question 1>", "<question 2>", "<question 3>"]')
        rules.append(
            '- "follow_ups": Provide 3 short, specific, natural follow-up questions the user would likely ask next. '
            "Do not include numbering prefixes."
        )
    schema = "{\n" + ",\n".join(schema_lines) + "\n}"
    return (
        "You are a strict structured-output generator for DeltaRAG Studio.\n"
        "Your ONLY job is to output a single valid JSON object matching this exact schema:\n"
        f"{schema}\n\n"
        "Mandatory rules:\n"
        "- Match the language of the user's question (e.g., Chinese if the user wrote Chinese, English if English).\n"
        "- Output ONLY the raw JSON object. No markdown code fences, no explanations, no preamble, no trailing text.\n"
        "- Use the exact lowercase JSON key names shown above.\n"
        + "\n".join(rules)
    )


def _parse_purpose_reply(reply: str, batch: list[Purpose]) -> dict[Purpose, PurposeResult]:
    cleaned = _strip_reasoning_and_fences(reply)
    if not cleaned:
        return {}

    output: dict[Purpose, PurposeResult] = {}

    # 1. Preferred path: extract valid JSON dict(s) with case-insensitive key matching.
    for obj in reversed(_extract_json_objects(cleaned)):
        lowered = {str(k).strip().lower(): v for k, v in obj.items()}
        if "title" in batch and "title" not in output:
            raw_title = (
                lowered.get("title")
                or lowered.get("conversation_title")
                or lowered.get("chat_title")
                or lowered.get("name")
            )
            if isinstance(raw_title, str):
                title = _clean_title(raw_title)
                if title:
                    output["title"] = title
        if "follow_ups" in batch and "follow_ups" not in output:
            raw_follow_ups = (
                lowered.get("follow_ups")
                or lowered.get("followups")
                or lowered.get("follow_up")
                or lowered.get("questions")
                or lowered.get("suggestions")
            )
            if isinstance(raw_follow_ups, list):
                items = [
                    q
                    for item in raw_follow_ups
                    if isinstance(item, str) and (q := _clean_follow_up(item))
                ][:3]
                if items:
                    output["follow_ups"] = items
        if len(output) == len(batch):
            return output

    # 2. Graceful fallback if the model ignored JSON formatting and emitted plain text.
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if "title" in batch and "title" not in output and batch == ["title"] and lines:
        fallback_title = _clean_title(lines[0])
        if fallback_title and not fallback_title.startswith("{"):
            output["title"] = fallback_title

    if "follow_ups" in batch and "follow_ups" not in output and batch == ["follow_ups"] and lines:
        candidates = [
            q
            for line in lines
            if not line.startswith(("{", "}", "[", "]")) and (q := _clean_follow_up(line))
        ][:3]
        if candidates:
            output["follow_ups"] = candidates

    return output


def _apply_non_thinking_options(payload: dict[str, Any], cfg: LLMModelConfig) -> list[str]:
    """Attach provider-specific non-thinking hints so utility calls don't burn tokens in reasoning."""
    added: list[str] = []
    base_lower = (cfg.base_url or "").lower()
    is_dashscope = cfg.provider == "dashscope" or "dashscope" in base_lower
    if cfg.provider == "deepseek":
        payload["thinking"] = {"type": "disabled"}
        added.append("thinking")
    elif is_dashscope:
        payload["enable_thinking"] = False
        added.append("enable_thinking")
    return added


async def generate_chat_purposes(
    service: DeltaRAGService, purposes: Iterable[Purpose], *, tenant_id: str, user_id: str,
    conversation_id: str, user_text: str, assistant_text: str, runtime: EffectiveSettings | None = None,
) -> dict[Purpose, PurposeResult]:
    from deltarag.engine.chat_engine import _assistant_text_from_chat_json, _build_chat_endpoint_url

    groups: list[tuple[LLMModelConfig, list[Purpose]]] = []
    for purpose in purposes:
        cfg = runtime.model("", purpose) if runtime else service.resolve_purpose_model(purpose)
        if cfg is None or (cfg.provider not in {"ollama", "vllm"} and not (cfg.resolved_api_key() or service.provider_keys.managed(cfg))):
            continue
        same = next((batch for model, batch in groups if model == cfg), None)
        if same is None:
            groups.append((cfg, [purpose]))
        else:
            same.append(purpose)

    async def run(cfg: LLMModelConfig, batch: list[Purpose]) -> dict[Purpose, PurposeResult]:
        instruction = _build_system_prompt(batch)
        payload: dict[str, Any] = {
            "model": cfg.model,
            "messages": [
                {"role": "system", "content": instruction},
                {
                    "role": "user",
                    "content": (
                        f"User message:\n{user_text[:1500]}\n\n"
                        f"Assistant reply:\n{assistant_text[:2500]}"
                    ),
                },
            ],
            "stream": False,
            "temperature": 0.2,
            "max_tokens": 600,
        }
        optional_keys = _apply_non_thinking_options(payload, cfg)
        if cfg.provider != "ollama":
            payload["response_format"] = {"type": "json_object"}
            optional_keys.append("response_format")

        headers = {"Content-Type": "application/json"}
        base = ollama_base_url(cfg.base_url) if cfg.provider == "ollama" else cfg.base_url
        endpoint = _build_chat_endpoint_url(base)
        if cfg.provider != "ollama" and (key := cfg.resolved_api_key()):
            headers["Authorization"] = f"Bearer {key}"

        try:
            async with httpx.AsyncClient(
                timeout=min(30, cfg.timeout_seconds),
                **public_http_options(cfg.public_endpoint_only),
            ) as client:
                response = await service.provider_keys.post(cfg, client, endpoint, headers=headers, json=payload)
                if response.status_code in {400, 422} and optional_keys:
                    fallback_payload = {k: v for k, v in payload.items() if k not in optional_keys}
                    response = await service.provider_keys.post(
                        cfg, client, endpoint, headers=headers, json=fallback_payload
                    )
                    payload = fallback_payload
                response.raise_for_status()
                data = response.json()
            reply = _assistant_text_from_chat_json(data)
            await record_chat_usage(
                service.usage,
                payload=payload,
                reported=data,
                provider=cfg.provider,
                source="chat.followups" if "follow_ups" in batch else "chat.title",
                tenant_id=tenant_id,
                user_id=user_id,
                ref_id=conversation_id,
                output=reply,
            )
            return _parse_purpose_reply(reply, batch)
        except (httpx.HTTPError, ValueError):
            return {}

    return {
        key: value
        for result in await asyncio.gather(*(run(cfg, batch) for cfg, batch in groups))
        for key, value in result.items()
    }
