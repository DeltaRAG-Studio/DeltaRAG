"""Per-user IM channels.

The shape follows WeKnora: a channel binds one bot identity to one knowledge
base, stores credentials separately from the public summary, and receives
platform events at `/api/v1/im/callback/{channel_id}`. Telegram and Feishu
answer over webhook. QQ exposes an access-token check plus the same callback.
WeChat iLink is bound by QR code and uses a background long poll.
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from deltarag.security import ENC_PREFIX, SecretBox
from deltarag.storage.base import StorageBackend

IM_STATE_KEY = "im_channels_state"
PLATFORMS = ("telegram", "feishu", "wechat", "qq")
UNBOUND_WORKSPACE_DETAIL = (
    "This channel is not bound to a workspace. Open it in Settings, choose a knowledge base, and save to bind it."
)
T = TypeVar("T")

_SECRET_KEYS = {
    "telegram": ("bot_token", "secret_token"),
    "feishu": ("app_secret", "verification_token", "encrypt_key"),
    "wechat": ("bot_token",),
    "qq": ("client_secret",),
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def empty_state() -> dict[str, Any]:
    return {"channels": []}


async def load_channels(storage: StorageBackend) -> list[dict[str, Any]]:
    row = await storage.get_setting(IM_STATE_KEY)
    return _channels(row[0]) if row else []


def _channels(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    rows = data.get("channels")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def channel_credentials(channel: dict[str, Any], box: SecretBox) -> dict[str, Any]:
    """Only open a selected channel, never an entire workspace's channel list."""
    credentials = dict(channel.get("credentials") or {})
    for key in _SECRET_KEYS[channel["platform"]]:
        if credentials.get(key):
            credentials[key] = box.decrypt(credentials[key])
    return credentials


def _seal_channels(rows: list[dict[str, Any]], box: SecretBox, previous: SecretBox | None) -> bool:
    changed = False
    for channel in rows:
        credentials = channel.get("credentials")
        if not isinstance(credentials, dict):
            continue
        for key in _SECRET_KEYS.get(channel.get("platform"), ()):
            value = credentials.get(key)
            if not value:
                continue
            sealed = box.encrypt(previous.decrypt(value) if previous else value)
            if sealed != value:
                credentials[key] = sealed
                changed = True
    return changed


async def rekey_channels(
    storage: StorageBackend, box: SecretBox, *, previous: SecretBox | None = None,
) -> None:
    """Seal legacy values at startup, or rewrap the IM row offline with the prior key."""
    for _ in range(12):
        current = await storage.get_setting(IM_STATE_KEY)
        if not current or not _seal_channels(_channels(current[0]), box, previous):
            return
        if await storage.compare_and_put_setting(IM_STATE_KEY, current[0], current[1]):
            return
    raise RuntimeError("IM channels changed concurrently. Try again.")


async def mutate_channels(
    storage: StorageBackend, update: Callable[[list[dict[str, Any]]], T], *, box: SecretBox,
) -> T:
    for _ in range(12):
        current = await storage.get_setting(IM_STATE_KEY)
        rows = _channels(current[0]) if current else []
        result = update(rows)
        _seal_channels(rows, box, None)
        if await storage.compare_and_put_setting(IM_STATE_KEY, {"channels": rows}, current[1] if current else None):
            return result
    raise RuntimeError("IM channels changed concurrently. Try again.")


def workspace_binding_issue(channel: dict[str, Any]) -> str:
    if str(channel.get("tenant_id") or "").strip():
        return ""
    return UNBOUND_WORKSPACE_DETAIL


def public_channel(channel: dict[str, Any], *, base_url: str) -> dict[str, Any]:
    creds = channel.get("credentials") if isinstance(channel.get("credentials"), dict) else {}
    issue = workspace_binding_issue(channel)
    return {
        "channel_id": channel["channel_id"],
        "platform": channel["platform"],
        "name": channel.get("name") or "",
        "mode": channel.get("mode") or default_mode(channel["platform"]),
        "enabled": bool(channel.get("enabled")),
        "collection_name": channel.get("collection_name") or "",
        "locale": channel.get("locale") or "en",
        "credentials_configured": _credentials_ready(channel["platform"], creds),
        "callback_url": (
            f"{base_url.rstrip('/')}/api/v1/im/callback/{channel['channel_id']}"
            if base_url and channel["platform"] != "wechat" else ""
        ),
        "last_error": channel.get("last_error") or "",
        "last_message_at": channel.get("last_message_at") or "",
        "created_at": channel.get("created_at") or "",
        "workspace_bound": not issue,
        "action_required": issue,
    }


def default_mode(platform: str) -> str:
    if platform == "wechat":
        return "longpoll"
    if platform == "qq":
        return "websocket"
    return "webhook"


def _credentials_ready(platform: str, creds: dict[str, Any]) -> bool:
    if platform == "telegram":
        return bool(creds.get("bot_token") and creds.get("secret_token"))
    if platform == "feishu":
        return bool(creds.get("app_id") and creds.get("app_secret") and creds.get("verification_token"))
    if platform == "wechat":
        return bool(creds.get("bot_token") and creds.get("ilink_bot_id") and creds.get("ilink_user_id"))
    if platform == "qq":
        return bool(creds.get("app_id") and creds.get("client_secret"))
    return False


def _bot_identity(platform: str, creds: dict[str, Any]) -> str:
    if platform == "feishu":
        return f"feishu:{creds.get('app_id') or ''}"
    if platform == "qq":
        return f"qq:{creds.get('app_id') or ''}"
    if platform == "wechat":
        return f"wechat:{creds.get('ilink_bot_id') or ''}"
    token = str(creds.get("bot_token") or "")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] if token else ""
    return f"telegram:{digest}"


def merge_credentials(platform: str, current: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(current)
    allowed = {
        "telegram": {"bot_token", "secret_token"},
        "feishu": {"app_id", "app_secret", "verification_token", "encrypt_key"},
        "wechat": {"bot_token", "ilink_bot_id", "ilink_user_id", "baseurl"},
        "qq": {"app_id", "client_secret", "api_base_url", "gateway_url"},
    }[platform]
    for key in allowed:
        if key not in incoming:
            continue
        value = incoming.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if key in _SECRET_KEYS[platform] and text == "":
            continue
        if key in _SECRET_KEYS[platform] and text.startswith(ENC_PREFIX):
            raise ValueError("Enter a new credential or leave it blank.")
        merged[key] = text
    return merged


def upsert_channel(
    channels: list[dict[str, Any]],
    *,
    owner_user_id: str,
    channel_id: str | None,
    platform: str,
    name: str,
    mode: str,
    enabled: bool,
    collection_name: str,
    locale: str,
    credentials: dict[str, Any] | None,
) -> dict[str, Any]:
    if platform not in PLATFORMS:
        raise ValueError("Unsupported IM platform.")
    chosen_mode = mode or default_mode(platform)
    if platform == "wechat":
        chosen_mode = "longpoll"
    if platform == "qq" and chosen_mode not in {"websocket", "webhook"}:
        chosen_mode = "websocket"
    if platform in {"telegram", "feishu"} and chosen_mode not in {"webhook", "websocket"}:
        chosen_mode = "webhook"
    if locale and locale not in {"en", "zh"}:
        raise ValueError("Reply language must be en or zh.")

    existing = next((row for row in channels if row.get("channel_id") == channel_id), None)
    if channel_id and (existing is None or existing.get("owner_user_id") != owner_user_id):
        raise KeyError("IM channel not found.")
    if existing and existing.get("platform") != platform:
        raise ValueError("The platform of an existing IM channel cannot be changed.")
    current_creds = existing.get("credentials") if existing else {}
    if not isinstance(current_creds, dict):
        current_creds = {}
    creds = merge_credentials(platform, current_creds, credentials or {})
    # Metadata-only edits keep the identity derived from the original plaintext.
    if platform == "telegram" and existing and str(creds.get("bot_token") or "").startswith(ENC_PREFIX):
        identity = existing.get("bot_identity") or ""
    else:
        identity = _bot_identity(platform, creds)
    if identity.endswith(":"):
        identity = ""
    if identity:
        for row in channels:
            if row.get("channel_id") == (existing or {}).get("channel_id"):
                continue
            if row.get("bot_identity") == identity:
                raise ValueError("This bot is already connected to another channel.")

    now = _now()
    record = existing or {
        "channel_id": f"im_{uuid.uuid4().hex[:12]}",
        "owner_user_id": owner_user_id,
        "created_at": now,
    }
    record.update(
        {
            "platform": platform,
            "name": (name or platform).strip()[:60],
            "mode": chosen_mode,
            "enabled": enabled,
            "collection_name": collection_name.strip(),
            "locale": locale or "en",
            "credentials": creds,
            "bot_identity": identity,
            "updated_at": now,
        }
    )
    if existing is None:
        channels.append(record)
    return record


async def answer_with_collection(service: Any, channel: dict[str, Any], text: str) -> str:
    query = text.strip()
    if not query:
        return "Send a question and I will search the connected knowledge base."
    collection = str(channel.get("collection_name") or "").strip()
    if not collection:
        return "This channel is connected, but no knowledge base is selected yet."
    try:
        result = await service.search(
            collection_name=collection,
            query=query,
            top_k=3,
            latency_mode="fast",
        )
    except Exception:
        return "I could not search the knowledge base."
    if not result.hits:
        return "I could not find a matching passage in the connected knowledge base."
    lines = []
    for index, hit in enumerate(result.hits[:3], start=1):
        snippet = (hit.context_envelope or hit.chunk.text or "").strip().replace("\n", " ")
        lines.append(f"{index}. {snippet[:500]}")
    return "\n\n".join(lines)[:3500]


async def telegram_get_me(token: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(f"https://api.telegram.org/bot{token}/getMe")
        data = response.json()
    if not data.get("ok"):
        raise ValueError(str(data.get("description") or "Telegram rejected the bot token."))
    return data["result"]


async def telegram_send(token: str, chat_id: int | str, text: str) -> None:
    async with httpx.AsyncClient(timeout=20.0) as client:
        await client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text[:4000]},
        )


async def feishu_token(app_id: str, app_secret: str) -> str:
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        data = response.json()
    token = str(data.get("tenant_access_token") or "")
    if not token:
        raise ValueError(str(data.get("msg") or "Feishu rejected the app credentials."))
    return token


async def feishu_reply(token: str, message_id: str, text: str) -> None:
    async with httpx.AsyncClient(timeout=20.0) as client:
        await client.post(
            f"https://open.feishu.cn/open-apis/im/v1/messages/{message_id}/reply",
            headers={"Authorization": f"Bearer {token}"},
            json={"msg_type": "text", "content": json.dumps({"text": text[:3500]}, ensure_ascii=False)},
        )


async def qq_access_token(app_id: str, client_secret: str) -> str:
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            "https://bots.qq.com/app/getAppAccessToken",
            json={"appId": app_id, "clientSecret": client_secret},
        )
        data = response.json()
    token = str(data.get("access_token") or "")
    if not token:
        raise ValueError("QQ bot rejected the app credentials.")
    return token


def decrypt_feishu(encrypt_key: str, payload: str) -> dict[str, Any]:
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    raw = base64.b64decode(payload)
    iv, ciphertext = raw[:16], raw[16:]
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    pad = padded[-1]
    if pad < 1 or pad > 16:
        raise ValueError("Feishu payload padding is invalid.")
    decoded = json.loads(padded[:-pad].decode("utf-8"))
    if not isinstance(decoded, dict):
        raise TypeError("Feishu payload is not an object.")
    return decoded


def parse_telegram_update(body: dict[str, Any]) -> tuple[int | str, str] | None:
    message = body.get("message") or body.get("edited_message") or {}
    if not isinstance(message, dict):
        return None
    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
    text = str(message.get("text") or "").strip()
    chat_id = chat.get("id")
    if chat_id is None or not text or text.startswith("/"):
        if text.startswith("/start"):
            return chat_id, ""
        return None
    return chat_id, text


def parse_feishu_event(body: dict[str, Any]) -> tuple[str, str] | None:
    if body.get("type") == "url_verification" or body.get("challenge"):
        return None
    event = body.get("event") if isinstance(body.get("event"), dict) else body
    message = event.get("message") if isinstance(event, dict) else None
    if not isinstance(message, dict):
        return None
    message_id = str(message.get("message_id") or "")
    if message.get("message_type") != "text" or not message_id:
        return None
    content = message.get("content")
    text = ""
    if isinstance(content, str):
        try:
            text = str(json.loads(content).get("text") or "")
        except json.JSONDecodeError:
            text = content
    elif isinstance(content, dict):
        text = str(content.get("text") or "")
    text = text.strip()
    if not text:
        return None
    return message_id, text
