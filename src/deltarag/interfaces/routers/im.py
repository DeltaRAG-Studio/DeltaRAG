from __future__ import annotations

from datetime import UTC, datetime
from secrets import compare_digest
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from deltarag.auth import has_permission
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.im_channels import (
    answer_with_collection,
    decrypt_feishu,
    default_mode,
    feishu_reply,
    feishu_token,
    load_channels,
    parse_feishu_event,
    parse_telegram_update,
    public_channel,
    qq_access_token,
    save_channels,
    telegram_get_me,
    telegram_send,
    upsert_channel,
)
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.requests import ImChannelUpsert
from deltarag.interfaces.routers.identity import _origin
from deltarag.storage.tenant_context import tenant_scope


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def _user(request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return user

    async def _binding(request: Request, name: str) -> str:
        if name:
            tenant_id = await access.assert_collection_access(request, name)
            with tenant_scope(tenant_id):
                if await svc.storage.get_collection(name) is None:
                    raise HTTPException(status_code=404, detail="Knowledge base not found.")
            return tenant_id
        _, tenant_id, _, _ = await access.resolve_tenant_context(request, required_permission="docs:read")
        return tenant_id

    @router.get("/api/v1/im/channels")
    async def list_im_channels(request: Request) -> list[dict[str, Any]]:
        user = await _user(request)
        config = await load_identity(svc.storage)
        channels = await load_channels(svc.storage)
        return [
            public_channel(row, base_url=_origin(svc, request, config))
            for row in channels
            if row.get("owner_user_id") == user["user_id"]
        ]

    @router.post("/api/v1/im/channels")
    async def create_im_channel(req: ImChannelUpsert, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel integrations")
        user = await _user(request)
        tenant_id = await _binding(request, req.collection_name.strip())
        channels = await load_channels(svc.storage)
        try:
            record = upsert_channel(
                channels,
                owner_user_id=user["user_id"],
                channel_id=None,
                platform=req.platform,
                name=req.name,
                mode=req.mode or default_mode(req.platform),
                enabled=req.enabled,
                collection_name=req.collection_name,
                locale=req.locale,
                credentials=req.credentials,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        record["tenant_id"] = tenant_id
        await save_channels(svc.storage, channels)
        config = await load_identity(svc.storage)
        return public_channel(record, base_url=_origin(svc, request, config))

    @router.put("/api/v1/im/channels/{channel_id}")
    async def update_im_channel(
        channel_id: str, req: ImChannelUpsert, request: Request
    ) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel integrations")
        user = await _user(request)
        tenant_id = await _binding(request, req.collection_name.strip())
        channels = await load_channels(svc.storage)
        try:
            record = upsert_channel(
                channels,
                owner_user_id=user["user_id"],
                channel_id=channel_id,
                platform=req.platform,
                name=req.name,
                mode=req.mode or default_mode(req.platform),
                enabled=req.enabled,
                collection_name=req.collection_name,
                locale=req.locale,
                credentials=req.credentials,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        record["tenant_id"] = tenant_id
        await save_channels(svc.storage, channels)
        config = await load_identity(svc.storage)
        return public_channel(record, base_url=_origin(svc, request, config))

    @router.delete("/api/v1/im/channels/{channel_id}")
    async def delete_im_channel(channel_id: str, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel integrations")
        user = await _user(request)
        channels = await load_channels(svc.storage)
        kept = [
            row
            for row in channels
            if not (row.get("channel_id") == channel_id and row.get("owner_user_id") == user["user_id"])
        ]
        if len(kept) == len(channels):
            raise HTTPException(status_code=404, detail="IM channel not found.")
        await save_channels(svc.storage, kept)
        return {"deleted": channel_id}

    @router.post("/api/v1/im/channels/{channel_id}/test")
    async def test_im_channel(channel_id: str, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel testing")
        user = await _user(request)
        channels = await load_channels(svc.storage)
        channel = next(
            (
                row
                for row in channels
                if row.get("channel_id") == channel_id and row.get("owner_user_id") == user["user_id"]
            ),
            None,
        )
        if channel is None:
            raise HTTPException(status_code=404, detail="IM channel not found.")
        creds = channel.get("credentials") if isinstance(channel.get("credentials"), dict) else {}
        try:
            detail = await _test_platform(channel["platform"], creds)
        except Exception as exc:
            channel["last_error"] = "The provider did not accept the connection."
            await save_channels(svc.storage, channels)
            raise HTTPException(status_code=400, detail=channel["last_error"]) from exc
        channel["last_error"] = ""
        await save_channels(svc.storage, channels)
        return {"ok": True, "detail": detail}

    @router.api_route("/api/v1/im/callback/{channel_id}", methods=["GET", "POST"])
    async def im_callback(channel_id: str, request: Request) -> Any:
        channels = await load_channels(svc.storage)
        channel = next((row for row in channels if row.get("channel_id") == channel_id), None)
        if channel is None or not channel.get("enabled"):
            raise HTTPException(status_code=404, detail="IM channel not found.")
        body: dict[str, Any] = {}
        if request.method == "POST":
            try:
                parsed = await request.json()
                body = parsed if isinstance(parsed, dict) else {}
            except Exception:
                body = {}
        creds = channel.get("credentials") if isinstance(channel.get("credentials"), dict) else {}
        platform = channel["platform"]
        try:
            if platform == "feishu":
                return await _handle_feishu(svc, channel, body, creds)
            if platform == "telegram":
                return await _handle_telegram(svc, channel, request, body, creds)
            if platform == "qq":
                return JSONResponse({"ok": True, "platform": "qq"})
            return JSONResponse({"ok": True, "platform": platform})
        except HTTPException:
            raise
        except Exception:
            channel["last_error"] = "The provider callback could not be processed."
            await save_channels(svc.storage, channels)
            return JSONResponse({"ok": False}, status_code=200)

    return router


async def _scoped_answer(svc: DeltaRAGService, channel: dict[str, Any], text: str) -> str:
    tenant_id = str(channel.get("tenant_id") or "")
    actor = await svc.rbac.workspace_actor(channel["owner_user_id"], tenant_id)
    if actor is None or not has_permission(actor["effective_role"], "docs:read"):
        raise HTTPException(status_code=403, detail="Channel owner cannot access this workspace.")
    with tenant_scope(tenant_id):
        name = channel.get("collection_name")
        if name:
            collection = await svc.storage.get_collection(name)
            if collection is None or collection.tenant_id != tenant_id or not await svc.rbac.collection_access_level(
                actor, name=collection.name, tenant_id=tenant_id, created_by=collection.created_by,
            ):
                raise HTTPException(status_code=403, detail="Channel knowledge base is unavailable.")
        return await answer_with_collection(svc, channel, text)


def _verify_webhook(expected: Any, actual: Any) -> None:
    if not expected or not isinstance(actual, str) or not compare_digest(str(expected).encode(), actual.encode()):
        raise HTTPException(status_code=403, detail="Webhook verification failed.")


async def _test_platform(platform: str, creds: dict[str, Any]) -> str:
    if platform == "telegram":
        me = await telegram_get_me(str(creds.get("bot_token") or ""))
        return f"Telegram bot @{me.get('username') or me.get('id')} is reachable."
    if platform == "feishu":
        await feishu_token(str(creds.get("app_id") or ""), str(creds.get("app_secret") or ""))
        return "Feishu app credentials were accepted."
    if platform == "qq":
        await qq_access_token(str(creds.get("app_id") or ""), str(creds.get("client_secret") or ""))
        return "QQ bot access token was issued."
    if platform == "wechat":
        if not creds.get("bot_token") or not creds.get("ilink_bot_id"):
            raise ValueError("WeChat iLink requires both a bot token and an iLink bot id.")
        return "WeChat iLink credentials are saved. Long-poll uses these values the same way WeKnora does."
    raise ValueError("Unsupported IM platform.")


async def _handle_telegram(
    svc: DeltaRAGService,
    channel: dict[str, Any],
    request: Request,
    body: dict[str, Any],
    creds: dict[str, Any],
) -> JSONResponse:
    _verify_webhook(creds.get("secret_token"), request.headers.get("x-telegram-bot-api-secret-token"))
    parsed = parse_telegram_update(body)
    if parsed is None:
        return JSONResponse({"ok": True})
    chat_id, text = parsed
    if not text:
        reply = "DeltaRAG is connected. Send a question to search this knowledge base."
    else:
        reply = await _scoped_answer(svc, channel, text)
    token = str(creds.get("bot_token") or "")
    if token and chat_id is not None:
        await telegram_send(token, chat_id, reply)
    channel["last_message_at"] = datetime.now(UTC).isoformat()
    channel["last_error"] = ""
    channels = await load_channels(svc.storage)
    for row in channels:
        if row.get("channel_id") == channel["channel_id"]:
            row.update({"last_message_at": channel["last_message_at"], "last_error": ""})
    await save_channels(svc.storage, channels)
    return JSONResponse({"ok": True})


async def _handle_feishu(
    svc: DeltaRAGService,
    channel: dict[str, Any],
    body: dict[str, Any],
    creds: dict[str, Any],
) -> JSONResponse:
    if body.get("encrypt") and creds.get("encrypt_key"):
        body = decrypt_feishu(str(creds["encrypt_key"]), str(body["encrypt"]))
    header = body.get("header")
    token = header.get("token") if isinstance(header, dict) else body.get("token")
    _verify_webhook(creds.get("verification_token"), token)
    challenge = body.get("challenge")
    if body.get("type") == "url_verification" and challenge:
        return JSONResponse({"challenge": challenge})
    parsed = parse_feishu_event(body)
    if parsed is None:
        return JSONResponse({"ok": True})
    message_id, text = parsed
    reply = await _scoped_answer(svc, channel, text)
    access_token = await feishu_token(str(creds.get("app_id") or ""), str(creds.get("app_secret") or ""))
    await feishu_reply(access_token, message_id, reply)
    return JSONResponse({"ok": True})
