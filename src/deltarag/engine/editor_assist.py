from __future__ import annotations

import re
from typing import Any

import httpx

from deltarag.engine.chat_engine import _assistant_text_from_chat_json, _build_chat_endpoint_url
from deltarag.engine.chat_usage import record_chat_usage
from deltarag.engine.public_transport import public_http_options
from deltarag.engine.resource_scopes import EffectiveSettings
from deltarag.providers.ollama import ollama_base_url

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE)

_ACTIONS: dict[str, str] = {
    "improve": "Polish the writing: fix grammar, clarity, and flow while preserving meaning and facts.",
    "expand": "Expand the text with concrete detail, examples, or reasoning. Keep the same voice.",
    "shorten": "Tighten the text to its essential points without losing required facts.",
    "continue": "Continue writing naturally from where the text stops.",
    "outline": "Turn the text into a clear hierarchical outline with headings and bullets.",
    "summarize": "Summarize the text into a short, information-dense digest.",
    "translate": "Translate the text, keeping its formatting and terminology.",
    "tone": "Rewrite the text in a professional, neutral documentation tone.",
}

_SYSTEM = (
    "You are the in-app writing assistant of DeltaRAG Studio, a precision Markdown documentation editor.\n"
    "Mandatory output contract:\n"
    "- Output ONLY the final Markdown text ready to be inserted directly into the document.\n"
    "- Do NOT include any preamble, greeting, explanation, commentary, <think> tags, or outer ```markdown code fences.\n"
    "- Do NOT echo the input delimiter markers (such as '---' or 'Task:').\n"
    "- Preserve existing Markdown headings, lists, links, inline code, code blocks, tables, and numbers unless the task asks to change them.\n"
    "- Strictly write the result in the requested Answer language."
)


class EditorAssistError(ValueError):
    pass


def _clean_reply(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    cleaned = _THINK_OPEN_RE.sub("", cleaned).strip()
    if cleaned.startswith("```") and cleaned.endswith("```") and len(cleaned) > 8:
        first_newline = cleaned.find("\n")
        if first_newline > 0:
            cleaned = cleaned[first_newline + 1 : -3].strip()
    if cleaned.startswith("---\n") and cleaned.endswith("\n---") and len(cleaned) > 8:
        cleaned = cleaned[4:-4].strip()
    return cleaned


async def assist_text(
    service: Any,
    *,
    action: str,
    tenant_id: str,
    text: str,
    instruction: str = "",
    locale: str = "en",
    runtime: EffectiveSettings | None = None,
) -> str:
    body = text.strip()
    if not body and not (action == "custom" and instruction.strip()):
        raise EditorAssistError("Select or write some text first.")
    if len(body) > 20000:
        raise EditorAssistError("The selection is too large; edit it in smaller parts.")

    llm_cfg = runtime.model("", "writing") if runtime else service.resolve_purpose_model("writing")
    if llm_cfg is None:
        raise EditorAssistError("Enable AI writing and configure a chat model for writing in Settings → Models.")
    is_ollama = llm_cfg.provider == "ollama"
    api_key = llm_cfg.resolved_api_key()
    if not (api_key or service.provider_keys.managed(llm_cfg)) and not is_ollama and llm_cfg.provider != "vllm":
        raise EditorAssistError("The chat model has no API key configured.")

    base_url = ollama_base_url(llm_cfg.base_url) if is_ollama else llm_cfg.base_url
    endpoint = _build_chat_endpoint_url(base_url)
    if not endpoint.startswith(("http://", "https://")):
        raise EditorAssistError("The chat model endpoint is not a valid URL.")

    lang = "Chinese" if str(locale).lower().startswith("zh") else "English"
    task = _ACTIONS.get(action, "")
    if action == "custom":
        task = instruction.strip() or "Rewrite the text as requested."
    elif instruction.strip():
        task = f"{task}\nAdditional instruction: {instruction.strip()}"
    if not task:
        raise EditorAssistError("Unknown editing action.")

    user_content = (
        f"Task: {task}\n"
        f"Answer language: {lang}\n"
        f"Source text:\n---\n{body}\n---"
    )
    payload: dict[str, Any] = {
        "model": llm_cfg.model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": user_content},
        ],
        "stream": False,
        "temperature": 0.4,
    }
    optional_keys: list[str] = []
    base_lower = (llm_cfg.base_url or "").lower()
    if llm_cfg.provider == "deepseek":
        payload["thinking"] = {"type": "disabled"}
        optional_keys.append("thinking")
    elif llm_cfg.provider == "dashscope" or "dashscope" in base_lower:
        payload["enable_thinking"] = False
        optional_keys.append("enable_thinking")

    headers = {"Content-Type": "application/json"}
    if api_key and not is_ollama:
        headers["Authorization"] = f"Bearer {api_key}"

    timeout = max(30.0, float(llm_cfg.timeout_seconds or 60))
    try:
        async with httpx.AsyncClient(timeout=timeout, **public_http_options(llm_cfg.public_endpoint_only)) as client:
            response = await service.provider_keys.post(llm_cfg, client, endpoint, headers=headers, json=payload)
            if response.status_code in {400, 422} and optional_keys:
                fallback_payload = {k: v for k, v in payload.items() if k not in optional_keys}
                response = await service.provider_keys.post(
                    llm_cfg, client, endpoint, headers=headers, json=fallback_payload
                )
                payload = fallback_payload
            response.raise_for_status()
            data = response.json()
            reply = _assistant_text_from_chat_json(data)
            await record_chat_usage(
                service.usage, payload=payload, reported=data, provider=llm_cfg.provider,
                source="editor", tenant_id=tenant_id, output=reply,
            )
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:200] if exc.response is not None else str(exc)
        raise EditorAssistError(f"The model rejected the request: {detail}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise EditorAssistError(f"The model request failed: {exc}") from exc

    cleaned = _clean_reply(reply)
    if not cleaned:
        raise EditorAssistError("The model returned an empty result.")
    return cleaned
