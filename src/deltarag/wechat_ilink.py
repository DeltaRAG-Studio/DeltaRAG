"""WeChat iLink self-binding and direct-message transport."""

from __future__ import annotations

import base64
import io
import secrets
from typing import Any
from urllib.parse import urlsplit

import httpx
import qrcode

BASE_URL = "https://ilinkai.weixin.qq.com"
_VERSION = "3.0.1"


class WechatError(ValueError):
    pass


class WechatSessionExpired(WechatError):
    pass


def trusted_wechat_origin(value: str) -> str:
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
        if (
            url.scheme == "https" and not url.username and not url.password
            and url.port in {None, 443} and not url.query and not url.fragment
            and url.path in {"", "/"} and url.hostname
            and url.hostname.lower().endswith(".weixin.qq.com")
        ):
            return f"https://{url.hostname.lower()}"
    except ValueError:
        pass
    raise WechatError("WeChat returned an unrecognized server address.")


def _headers(*, post: bool, token: str = "") -> dict[str, str]:
    version = int(_VERSION.split(".")[0]) * 65536 + int(_VERSION.split(".")[-1])
    headers = {"iLink-App-Id": "bot", "iLink-App-ClientVersion": str(version), "Accept": "application/json"}
    if post:
        headers["AuthorizationType"] = "ilink_bot_token"
        headers["X-WECHAT-UIN"] = base64.b64encode(str(secrets.randbits(32)).encode()).decode()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _request(
    client: httpx.AsyncClient, url: str, operation: str, *, post: bool = False,
    token: str = "", body: dict[str, Any] | None = None, params: dict[str, str] | None = None,
    timeout: float = 10,
) -> dict[str, Any]:
    endpoint = f"{trusted_wechat_origin(url)}/ilink/bot/{operation}"
    async with client.stream(
        "POST" if post else "GET", endpoint, params=params, json=body, timeout=timeout,
        headers=_headers(post=post, token=token), follow_redirects=False,
    ) as response:
        response.raise_for_status()
        data = bytearray()
        async for part in response.aiter_bytes(32 * 1024):
            data.extend(part)
            if len(data) > 1024 * 1024:
                raise WechatError("WeChat returned an oversized response.")
    import json

    result = json.loads(data)
    if not isinstance(result, dict):
        raise WechatError("WeChat returned an invalid response.")
    if operation != "get_qrcode_status":
        for key in ("ret", "errcode"):
            if result.get(key) == -14:
                raise WechatSessionExpired("The WeChat session expired. Scan again to reconnect.")
            if result.get(key) not in (None, 0):
                raise WechatError("WeChat rejected the request.")
    return result


async def new_qr() -> tuple[str, str]:
    async with httpx.AsyncClient() as client:
        result = await _request(
            client, BASE_URL, "get_bot_qrcode", post=True, params={"bot_type": "3"}, body={"local_token_list": []},
        )
    identifier, content = result.get("qrcode"), result.get("qrcode_img_content")
    if not isinstance(identifier, str) or not 0 < len(identifier) <= 2048:
        raise WechatError("WeChat did not return a QR session.")
    if not isinstance(content, str) or not 0 < len(content) <= 1024:
        raise WechatError("WeChat did not return a usable QR code.")
    output = io.BytesIO()
    qrcode.make(content).save(output, format="PNG")
    return identifier, "data:image/png;base64," + base64.b64encode(output.getvalue()).decode()


async def qr_status(origin: str, identifier: str, code: str = "") -> dict[str, Any]:
    params = {"qrcode": identifier}
    if code:
        params["verify_code"] = code
    try:
        async with httpx.AsyncClient() as client:
            return await _request(client, origin, "get_qrcode_status", params=params, timeout=36)
    except httpx.TimeoutException:
        return {"status": "wait"}


async def bot_post(
    client: httpx.AsyncClient, credentials: dict[str, str], operation: str, body: dict[str, Any],
    *, timeout: float = 10,
) -> dict[str, Any]:
    return await _request(
        client, credentials.get("baseurl") or BASE_URL, operation, post=True,
        token=credentials["bot_token"], timeout=timeout,
        body={**body, "base_info": {"channel_version": _VERSION, "bot_agent": "DeltaRAG"}},
    )
