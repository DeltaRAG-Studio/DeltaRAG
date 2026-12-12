"""Poll linked WeChat channels and answer the account that authorized the link."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException

from deltarag import wechat_ilink
from deltarag.engine.service import DeltaRAGService
from deltarag.im_channels import load_channels, mutate_channels
from deltarag.interfaces.im_access import authorize_channel_read, scoped_answer

logger = logging.getLogger(__name__)


def _eligible(row: dict[str, Any]) -> bool:
    credentials = row.get("credentials") or {}
    return bool(
        row.get("platform") == "wechat" and row.get("enabled") and row.get("tenant_id")
        and credentials.get("ilink_user_id") and credentials.get("bot_token")
    )


class WechatWorker:
    def __init__(self, service: DeltaRAGService) -> None:
        self.service = service
        self._tasks: dict[str, tuple[dict[str, str], asyncio.Task]] = {}

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self._reconcile()
                except Exception:
                    logger.warning("WeChat channel reconciliation failed")
                await asyncio.sleep(3)
        finally:
            for _credentials, task in self._tasks.values():
                task.cancel()
            await asyncio.gather(*(task for _, task in self._tasks.values()), return_exceptions=True)

    async def _reconcile(self) -> None:
        desired = {row["channel_id"]: row for row in await load_channels(self.service.storage) if _eligible(row)}
        for channel_id, (credentials, task) in list(self._tasks.items()):
            updated = desired.get(channel_id, {})
            if updated.get("credentials") != credentials:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                self._tasks.pop(channel_id, None)
        for channel_id, row in desired.items():
            if channel_id not in self._tasks:
                credentials = row["credentials"]
                self._tasks[channel_id] = credentials, asyncio.create_task(self._run_channel(channel_id, credentials))

    async def _run_channel(self, channel_id: str, saved: dict[str, str]) -> None:
        key = f"wechat_cursor:{channel_id}"
        try:
            token = self.service.secret_box.decrypt(saved["bot_token"])
            if not token:
                raise ValueError("Empty token")
        except ValueError:
            await self._record_status(channel_id, saved, error="WeChat credentials could not be read. Scan again.")
            return
        credentials = {**saved, "bot_token": token}
        identity = hashlib.sha256(token.encode()).hexdigest()
        retry = 2
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    current = await self._current(channel_id, saved)
                    if current is None:
                        return
                    if await self.service.rbac.workspace_actor(current["owner_user_id"], current["tenant_id"]) is None:
                        await asyncio.sleep(15)
                        continue
                    previous = await self.service.storage.get_setting(key)
                    state = previous[0] if previous and previous[0].get("identity") == identity else {}
                    updates = await wechat_ilink.bot_post(
                        client, credentials, "getupdates", {"get_updates_buf": state.get("cursor", "")}, timeout=42,
                    )
                    await self._respond(client, channel_id, saved, credentials, updates)
                    cursor = updates.get("get_updates_buf")
                    if cursor and isinstance(cursor, str) and cursor != state.get("cursor"):
                        await self.service.storage.put_setting(key, {"identity": identity, "cursor": cursor})
                    retry = 2
                    if not updates.get("msgs"):
                        await asyncio.sleep(0.5)
                except httpx.TimeoutException:
                    continue
                except wechat_ilink.WechatSessionExpired:
                    await self._record_status(channel_id, saved, error="The WeChat session expired. Scan again to reconnect.")
                    return
                except Exception:
                    logger.warning("WeChat long-poll request failed")
                    await asyncio.sleep(retry)
                    retry = min(60, retry * 2)

    async def _respond(
        self, client: httpx.AsyncClient, channel_id: str, saved: dict[str, str],
        credentials: dict[str, str], updates: dict[str, Any],
    ) -> None:
        for message in updates.get("msgs") or []:
            if not isinstance(message, dict) or message.get("message_type") != 1 or message.get("group_id"):
                continue
            sender = message.get("from_user_id")
            context = message.get("context_token")
            if sender != credentials["ilink_user_id"] or not context:
                continue
            text = "\n".join(
                str((item.get("text_item") or {}).get("text") or "")
                for item in message.get("item_list") or [] if isinstance(item, dict) and item.get("type") == 1
            ).strip()[:4000]
            current = await self._current(channel_id, saved)
            if not text or current is None:
                continue
            try:
                reply = await scoped_answer(self.service, current, text)
            except HTTPException:
                continue
            latest = await self._current(channel_id, saved)
            if latest is None or latest.get("collection_name") != current.get("collection_name"):
                continue
            try:
                await authorize_channel_read(self.service, latest)
            except HTTPException:
                continue
            message_identity = str(message.get("message_id") or context + "\n" + text)
            client_id = hashlib.sha256(f"{channel_id}\n{message_identity}".encode()).hexdigest()[:32]
            await wechat_ilink.bot_post(client, credentials, "sendmessage", {"msg": {
                "from_user_id": "", "to_user_id": sender, "client_id": client_id,
                "message_type": 2, "message_state": 2, "context_token": context,
                "item_list": [{"type": 1, "text_item": {"text": reply}}],
            }})
            await self._record_status(channel_id, saved, message=True)

    async def _current(self, channel_id: str, saved: dict[str, str]) -> dict[str, Any] | None:
        return next((
            row for row in await load_channels(self.service.storage)
            if row["channel_id"] == channel_id and row["credentials"] == saved and _eligible(row)
        ), None)

    async def _record_status(self, channel_id: str, saved: dict[str, str], *, error: str = "", message: bool = False) -> None:
        def apply(rows: list[dict[str, Any]]) -> None:
            for row in rows:
                if row["channel_id"] == channel_id and row.get("credentials") == saved:
                    row["last_error"] = error
                    if message:
                        row["last_message_at"] = datetime.now(UTC).isoformat()

        await mutate_channels(self.service.storage, apply, box=self.service.secret_box)
