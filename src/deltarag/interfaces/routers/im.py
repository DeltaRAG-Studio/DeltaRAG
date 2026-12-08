from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from secrets import compare_digest
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from deltarag import wechat_ilink
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.im_channels import (
    decrypt_feishu,
    default_mode,
    feishu_reply,
    feishu_token,
    load_channels,
    mutate_channels,
    parse_feishu_event,
    parse_telegram_update,
    public_channel,
    qq_access_token,
    telegram_get_me,
    telegram_send,
    upsert_channel,
    workspace_binding_issue,
)
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.im_access import scoped_answer
from deltarag.interfaces.requests import ImChannelUpsert
from deltarag.interfaces.routers import wechat
from deltarag.interfaces.routers.identity import _origin
from deltarag.interfaces.wechat_worker import WechatWorker
from deltarag.storage.tenant_context import tenant_scope


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_app):
        task = None if svc.cfg.demo.enabled else asyncio.create_task(WechatWorker(svc).run())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    router = APIRouter(lifespan=lifespan)
    router.include_router(wechat.create_router(svc, access))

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

    async def _save(request: Request, req: ImChannelUpsert, channel_id: str | None) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel integrations")
        user = await _user(request)
        tenant_id = await _binding(request, req.collection_name.strip())
        if req.platform == "wechat" and (not channel_id or req.credentials):
            raise HTTPException(status_code=400, detail="Use the QR code to link a WeChat channel.")

        def update(rows: list[dict[str, Any]]) -> dict[str, Any]:
            existing = next((row for row in rows if row["channel_id"] == channel_id), None)
            if existing and existing.get("tenant_id", tenant_id) != tenant_id:
                raise KeyError("IM channel not found in this workspace.")
            record = upsert_channel(
                rows, owner_user_id=user["user_id"], channel_id=channel_id, platform=req.platform,
                name=req.name, mode=req.mode or default_mode(req.platform), enabled=req.enabled,
                collection_name=req.collection_name, locale=req.locale, credentials=req.credentials,
            )
            record["tenant_id"] = tenant_id
            return record

        try:
            record = await mutate_channels(svc.storage, update)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        config = await load_identity(svc.storage)
        return public_channel(record, base_url=_origin(svc, request, config))

    @router.post("/api/v1/im/channels")
    async def create_im_channel(req: ImChannelUpsert, request: Request) -> dict[str, Any]:
        return await _save(request, req, None)

    @router.put("/api/v1/im/channels/{channel_id}")
    async def update_im_channel(channel_id: str, req: ImChannelUpsert, request: Request) -> dict[str, Any]:
        return await _save(request, req, channel_id)

    @router.delete("/api/v1/im/channels/{channel_id}")
    async def delete_im_channel(channel_id: str, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "IM channel integrations")
        user = await _user(request)
        def delete(rows: list[dict[str, Any]]) -> None:
            for idx, row in enumerate(rows):
                if row["channel_id"] == channel_id and row["owner_user_id"] == user["user_id"]:
                    rows.pop(idx)
                    return
            raise HTTPException(status_code=404, detail="IM channel not found.")

        await mutate_channels(svc.storage, delete)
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
        issue = workspace_binding_issue(channel)
        if issue:
            raise HTTPException(status_code=409, detail=issue)
        creds = channel.get("credentials") if isinstance(channel.get("credentials"), dict) else {}
        try:
            if channel["platform"] == "wechat":
                if not creds.get("ilink_user_id") or not creds.get("bot_token"):
                    raise HTTPException(status_code=400, detail="Scan the WeChat QR code to link the channel.")
                token = svc.secret_box.decrypt(creds["bot_token"])
                if not token:
                    raise ValueError("Missing token.")
                async with httpx.AsyncClient() as client:
                    response = await wechat_ilink.bot_post(
                        client, {**creds, "bot_token": token}, "getconfig", {"ilink_user_id": creds["ilink_user_id"]},
                    )
                if response.get("ret") != 0:
                    raise ValueError("WeChat rejected the token.")
                detail = "WeChat iLink credentials were accepted."
            else:
                detail = await _test_platform(channel["platform"], creds)
        except HTTPException:
            raise
        except Exception as exc:
            message = "The provider did not accept the connection."
            await _channel_status(svc, channel, last_error=message)
            raise HTTPException(status_code=400, detail=message) from exc
        await _channel_status(svc, channel, last_error="")
        return {"ok": True, "detail": detail}

    @router.api_route("/api/v1/im/callback/{channel_id}", methods=["GET", "POST"])
    async def im_callback(channel_id: str, request: Request) -> Any:
        channels = await load_channels(svc.storage)
        channel = next((row for row in channels if row.get("channel_id") == channel_id), None)
        if channel is None or not channel.get("enabled") or channel.get("platform") == "wechat":
            raise HTTPException(status_code=404, detail="IM channel not found.")
        issue = workspace_binding_issue(channel)
        if issue:
            raise HTTPException(status_code=409, detail=issue)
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
            await _channel_status(svc, channel, last_error="The provider callback could not be processed.")
            return JSONResponse({"ok": False}, status_code=200)

    return router


async def _channel_status(svc: DeltaRAGService, channel: dict[str, Any], **changes: Any) -> None:
    def update(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["channel_id"] == channel["channel_id"] and row.get("credentials") == channel.get("credentials"):
                row.update(changes)
                return

    await mutate_channels(svc.storage, update)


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
        reply = await scoped_answer(svc, channel, text)
    token = str(creds.get("bot_token") or "")
    if token and chat_id is not None:
        await telegram_send(token, chat_id, reply)
    await _channel_status(svc, channel, last_message_at=datetime.now(UTC).isoformat(), last_error="")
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
    reply = await scoped_answer(svc, channel, text)
    access_token = await feishu_token(str(creds.get("app_id") or ""), str(creds.get("app_secret") or ""))
    await feishu_reply(access_token, message_id, reply)
    return JSONResponse({"ok": True})
