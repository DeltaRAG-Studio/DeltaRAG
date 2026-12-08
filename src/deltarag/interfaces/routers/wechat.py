"""Same-account WeChat QR binding through the signed-in Studio session."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from deltarag import wechat_ilink
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.im_channels import load_channels, mutate_channels, public_channel, upsert_channel
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import tenant_scope


class LinkRequest(BaseModel):
    channel_id: str | None = Field(default=None, max_length=80)
    name: str = Field(default="WeChat", max_length=60)
    collection_name: str = Field(default="", max_length=200)
    locale: str = Field(default="en", pattern="^(en|zh)$")
    enabled: bool = True


class PollRequest(BaseModel):
    verify_code: str = Field(default="", pattern=r"^(?:[0-9]{4,8})?$")


@dataclass
class Link:
    owner: str
    tenant: str
    settings: LinkRequest
    remote_id: str
    expires: float
    origin: str = wechat_ilink.BASE_URL
    status: str = "waiting"
    verification_code: str = field(default="", repr=False)
    result: dict[str, Any] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def create_router(service: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()
    links: dict[str, Link] = {}
    starting: set[str] = set()

    async def _actor(request: Request) -> tuple[str, str]:
        reject_in_demo_mode(service, "WeChat iLink")
        token = access.extract_session_token(request)
        user = await service.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="A signed-in account is required.")
        _, tenant, _, _ = await access.resolve_tenant_context(request, required_permission="docs:read")
        return user["user_id"], tenant

    async def _check_target(request: Request, body: LinkRequest, owner: str, tenant: str) -> None:
        if body.collection_name:
            await access.assert_collection_access(request, body.collection_name)
            with tenant_scope(tenant):
                if not await service.storage.get_collection(body.collection_name):
                    raise HTTPException(status_code=404, detail="Knowledge base not found.")
        if body.channel_id and not any(
            row["channel_id"] == body.channel_id and row["owner_user_id"] == owner
            and row["platform"] == "wechat" and row.get("tenant_id", tenant) == tenant
            for row in await load_channels(service.storage)
        ):
            raise HTTPException(status_code=404, detail="WeChat channel not found in this workspace.")

    @router.post("/api/v1/im/wechat/link")
    async def start_link(body: LinkRequest, request: Request, response: Response) -> dict[str, str]:
        owner, tenant = await _actor(request)
        await _check_target(request, body, owner, tenant)
        now = time.monotonic()
        for key, link in list(links.items()):
            if link.expires <= now or (link.owner == owner and not link.lock.locked()):
                links.pop(key, None)
        if owner in starting or any(link.owner == owner for link in links.values()):
            raise HTTPException(status_code=409, detail="A WeChat linking request is already running.")
        if len(links) + len(starting) >= 64:
            raise HTTPException(status_code=429, detail="Too many pending WeChat scans. Try again shortly.")
        starting.add(owner)
        try:
            remote_id, png = await wechat_ilink.new_qr()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(status_code=502, detail="WeChat could not issue a QR code. Try again.") from exc
        finally:
            starting.discard(owner)
        key = uuid4().hex
        links[key] = Link(owner, tenant, body, remote_id, time.monotonic() + 300)
        response.headers["Cache-Control"] = "no-store"
        return {"link_id": key, "qr_image": png, "status": "waiting"}

    @router.post("/api/v1/im/wechat/link/{link_id}/status")
    async def poll_link(link_id: str, body: PollRequest, request: Request) -> dict[str, Any]:
        owner, tenant = await _actor(request)
        link = links.get(link_id)
        if link is None or (link.owner, link.tenant) != (owner, tenant):
            raise HTTPException(status_code=404, detail="WeChat link session not found.")
        async with link.lock:
            if link.result is not None:
                return {"status": "connected", "channel": link.result}
            if link.expires <= time.monotonic() or link.status == "expired":
                return {"status": "expired"}
            if link.status == "verification_required" and not body.verify_code:
                return {"status": link.status}
            if body.verify_code and link.status != "verification_required":
                raise HTTPException(status_code=400, detail="WeChat did not request a verification code.")
            if body.verify_code:
                link.verification_code = body.verify_code
                link.status = "verifying"
            try:
                update = await wechat_ilink.qr_status(link.origin, link.remote_id, link.verification_code)
                status = str(update.get("status", ""))
                if status == "scaned_but_redirect":
                    link.origin = wechat_ilink.trusted_wechat_origin(str(update.get("redirect_host", "")))
            except (httpx.HTTPError, ValueError) as exc:
                raise HTTPException(status_code=502, detail="WeChat linking is temporarily unavailable.") from exc
            if status == "confirmed":
                link.verification_code = ""
                # Permissions can change while the provider holds the long poll.
                if await _actor(request) != (owner, tenant):
                    raise HTTPException(status_code=403, detail="The active workspace changed during linking.")
                await _check_target(request, link.settings, owner, tenant)
                link.result = await _finish(service, link, update)
                return {"status": "connected", "channel": link.result}
            if "need_verifycode" in status:
                link.verification_code = ""
                link.status = "verification_required"
            elif status in {"expired", "verify_code_blocked", "binded_redirect"}:
                link.verification_code = ""
                link.status = "expired"
            elif status in {"scaned", "scaned_but_redirect"}:
                link.verification_code = ""
                link.status = "scanned"
            elif status == "wait" and link.status not in {"scanned", "verifying"}:
                link.status = "waiting"
            return {"status": link.status}

    return router


async def _finish(service: DeltaRAGService, link: Link, reply: dict[str, Any]) -> dict[str, Any]:
    try:
        creds = {key: reply[key] for key in ("bot_token", "ilink_bot_id", "ilink_user_id")}
        if any(not isinstance(val, str) or not 0 < len(val) <= 2048 for val in creds.values()):
            raise ValueError("Missing WeChat credential.")
        creds["baseurl"] = wechat_ilink.trusted_wechat_origin(str(reply.get("baseurl") or link.origin))
        creds["bot_token"] = service.secret_box.encrypt(creds["bot_token"])
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="WeChat returned incomplete linking credentials.") from exc
    settings = link.settings

    def write(rows: list[dict[str, Any]]) -> dict[str, Any]:
        row = upsert_channel(
            rows, owner_user_id=link.owner, channel_id=settings.channel_id, platform="wechat",
            name=settings.name, mode="longpoll", enabled=settings.enabled, collection_name=settings.collection_name,
            locale=settings.locale, credentials=creds,
        )
        row.update(tenant_id=link.tenant, last_error="")
        return public_channel(row, base_url="")

    try:
        return await mutate_channels(service.storage, write)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="WeChat channel no longer exists.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
