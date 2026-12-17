"""Authorization-code login for deltarag-cli.

The CLI is a public client. PKCE S256 is required, the callback must be
loopback HTTP, and the token response is an existing workspace API key.
The consent page never asks for a password.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from html import escape
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from deltarag.engine.api_keys import account_allows_scope, looks_like_api_key, normalise_scopes
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import tenant_scope

CLIENT_ID = "deltarag-cli"
_CODE_TTL = 60.0
_DEFAULT_SCOPES = (
    "docs:read",
    "tree:read",
    "search:read",
    "time_travel:read",
    "ingest:write",
    "docs:delete",
)
_OPTIONAL = {"ingest:write", "docs:delete"}


def _loopback_redirect(value: str) -> bool:
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "http" or host not in {"127.0.0.1", "::1"}:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.port:
        return False
    return parsed.path in {"", "/callback"}


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    async def _session(request: Request) -> tuple[str, dict]:
        return await access.require_workspace_permission(request, None, "docs:read")

    def _requested_scopes(raw: str) -> list[str]:
        chosen = [item.strip() for item in raw.split(",") if item.strip()] or list(_DEFAULT_SCOPES)
        return normalise_scopes(chosen)

    @router.get("/api/v1/oauth/cli/authorize")
    async def authorize(
        request: Request,
        response_type: str = "",
        client_id: str = "",
        redirect_uri: str = "",
        state: str = "",
        code_challenge: str = "",
        code_challenge_method: str = "",
        scope: str = "",
    ) -> HTMLResponse:
        _check_authorize(
            response_type, client_id, redirect_uri, state, code_challenge, code_challenge_method, scope,
        )
        try:
            tenant_id, user = await _session(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            parsed = urlsplit(str(request.url))
            nxt = parsed.path + (("?" + parsed.query) if parsed.query else "")
            target = "/login?next=" + quote(nxt, safe="")
            return RedirectResponse(target, status_code=302)
        allowed = [item for item in _requested_scopes(scope) if account_allows_scope(user, item)]
        return HTMLResponse(_consent_page(
            tenant_id=tenant_id,
            user=user,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=code_challenge,
            scope=allowed,
            chinese=_wants_chinese(request),
        ))

    @router.post("/api/v1/oauth/cli/authorize")
    async def approve(
        request: Request,
        redirect_uri: str = Form(),
        state: str = Form(),
        code_challenge: str = Form(),
        scope: list[str] | None = Form(default=None),
        confirm: str = Form(default=""),
    ) -> RedirectResponse:
        if confirm != "yes":
            raise HTTPException(status_code=400, detail="Login was not approved.")
        if not _loopback_redirect(redirect_uri) or not state or not code_challenge:
            raise HTTPException(status_code=400, detail="The callback is not a loopback address.")
        tenant_id, user = await _session(request)
        granted = []
        for item in scope or []:
            if item in _DEFAULT_SCOPES and item not in granted and account_allows_scope(user, item):
                granted.append(item)
        if not granted:
            raise HTTPException(status_code=400, detail="Select at least one scope.")
        code = secrets.token_urlsafe(32)
        await svc.storage.put_cli_auth_code(
            code=code,
            user_id=user["user_id"],
            tenant_id=tenant_id,
            redirect_uri=redirect_uri,
            challenge=code_challenge,
            scopes=granted,
            state=state,
            expires_at=(datetime.now(UTC) + timedelta(seconds=_CODE_TTL)).isoformat(),
        )
        parsed = urlsplit(redirect_uri)
        query = urlencode({"code": code, "state": state})
        location = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", query, ""))
        return RedirectResponse(location, status_code=302)

    @router.post("/api/v1/oauth/cli/device")
    async def start_device(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict) or body.get("client_id") != CLIENT_ID:
            raise HTTPException(status_code=400, detail="Unknown CLI client.")
        scopes = _requested_scopes(str(body.get("scope") or ""))
        device_code = secrets.token_urlsafe(32)
        user_code = _user_code()
        expires_at = (datetime.now(UTC) + timedelta(seconds=600)).isoformat()
        await svc.storage.put_cli_device_grant(
            device_code=device_code, user_code=user_code, scopes=scopes, expires_at=expires_at,
        )
        root = str(request.base_url).rstrip("/")
        return {
            "device_code": device_code,
            "user_code": _display_code(user_code),
            "verification_uri": root + "/api/v1/oauth/cli/device",
            "verification_uri_complete": root + "/api/v1/oauth/cli/device?user_code=" + user_code,
            "expires_in": 600,
            "interval": 2,
        }

    @router.get("/api/v1/oauth/cli/device")
    async def device_form(request: Request, user_code: str = "") -> HTMLResponse:
        try:
            tenant_id, user = await _session(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            nxt = "/api/v1/oauth/cli/device"
            if user_code:
                nxt += "?user_code=" + quote(user_code, safe="")
            return RedirectResponse("/login?next=" + quote(nxt, safe=""), status_code=302)
        return HTMLResponse(_device_page(
            tenant_id=tenant_id, user=user, user_code=_normalize_code(user_code),
            chinese=_wants_chinese(request),
        ))

    @router.post("/api/v1/oauth/cli/device/approve")
    async def approve_device(
        request: Request,
        user_code: str = Form(),
        confirm: str = Form(default=""),
    ) -> HTMLResponse:
        if confirm != "yes":
            raise HTTPException(status_code=400, detail="Login was not approved.")
        tenant_id, user = await _session(request)
        normalized = _normalize_code(user_code)
        granted = [
            item for item in _DEFAULT_SCOPES if account_allows_scope(user, item)
        ]
        if not granted:
            raise HTTPException(status_code=400, detail="Select at least one scope.")
        approved = await svc.storage.approve_cli_device_grant(
            normalized, user["user_id"], tenant_id, granted,
        )
        if not approved:
            raise HTTPException(status_code=400, detail="The device code is unknown or expired.")
        message = "终端可以继续了。" if _wants_chinese(request) else "The terminal can continue."
        return HTMLResponse(f"<p>{escape(message)}</p>")

    @router.post("/api/v1/oauth/cli/token")
    async def token(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="The token request must be a JSON object.")
        if body.get("grant_type") == "urn:ietf:params:oauth:grant-type:device_code":
            return await _redeem_device(svc, body)
        if body.get("client_id") != CLIENT_ID or body.get("grant_type") not in {None, "authorization_code"}:
            raise HTTPException(status_code=400, detail="Unknown CLI client.")
        code = str(body.get("code") or "")
        verifier = str(body.get("code_verifier") or "")
        redirect_uri = str(body.get("redirect_uri") or "")
        state = str(body.get("state") or "")
        row = await svc.storage.pop_cli_auth_code(code)
        if row is None:
            raise HTTPException(status_code=400, detail="The authorization code is unknown or expired.")
        if not state or not hmac.compare_digest(state, row["state"]):
            raise HTTPException(status_code=400, detail="The login state did not match.")
        if redirect_uri != row["redirect_uri"] or _challenge(verifier) != row["challenge"]:
            raise HTTPException(status_code=400, detail="The PKCE verifier or callback did not match.")
        with tenant_scope(row["tenant_id"]):
            key, plaintext = await svc.create_api_key(
                name="deltarag-cli",
                scopes=row["scopes"],
                tenant_id=row["tenant_id"],
                created_by=row["user_id"],
            )
        return {
            "access_token": plaintext,
            "token_type": "Bearer",
            "key_id": key["key_id"],
            "scope": " ".join(row["scopes"]),
            "workspace": row["tenant_id"],
        }

    @router.post("/api/v1/oauth/cli/revoke")
    async def revoke(request: Request) -> dict:
        token = access.extract_session_token(request)
        if not token or not looks_like_api_key(token):
            raise HTTPException(status_code=401, detail="An API key is required.")
        key = await svc.authenticate_api_key(token)
        if key is None:
            raise HTTPException(status_code=401, detail="Invalid or revoked API key.")
        with tenant_scope(key["tenant_id"]):
            await svc.revoke_api_key(key["key_id"], key["tenant_id"])
        return {"revoked": True}

    return router


def _user_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def _display_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}" if len(code) == 8 else code


def _normalize_code(value: str) -> str:
    return "".join(char for char in value.upper() if char.isalnum())


async def _redeem_device(svc: DeltaRAGService, body: dict) -> dict:
    if body.get("client_id") != CLIENT_ID:
        raise HTTPException(status_code=400, detail="Unknown CLI client.")
    row = await svc.storage.take_cli_device_grant(str(body.get("device_code") or ""))
    if row is None:
        raise HTTPException(status_code=400, detail="The device code is unknown or expired.")
    if row.get("status") != "approved":
        raise HTTPException(status_code=400, detail="authorization_pending")
    with tenant_scope(row["tenant_id"]):
        key, plaintext = await svc.create_api_key(
            name="deltarag-cli",
            scopes=row["scopes"],
            tenant_id=row["tenant_id"],
            created_by=row["user_id"],
        )
    return {
        "access_token": plaintext,
        "token_type": "Bearer",
        "key_id": key["key_id"],
        "scope": " ".join(row["scopes"]),
        "workspace": row["tenant_id"],
    }


def _device_page(*, tenant_id: str, user: dict, user_code: str, chinese: bool) -> str:
    title = "允许这台终端" if chinese else "Allow this terminal"
    lead = (
        "把终端里显示的代码填在下面。同意后，终端会拿到一把工作区密钥。"
        if chinese else
        "Enter the code shown in the terminal. Approving gives that terminal a workspace key."
    )
    label = "设备代码" if chinese else "Device code"
    button = "允许并返回终端" if chinese else "Approve and return to the terminal"
    name = escape(str(user.get("username") or user.get("email") or ""))
    return f"""<!DOCTYPE html>
<html lang="{'zh' if chinese else 'en'}">
<head><meta charset="utf-8"><title>{escape(title)}</title></head>
<body>
<main>
<h1>{escape(title)}</h1>
<p>{escape(lead)}</p>
<p>{escape(name)} · {escape(tenant_id)}</p>
<form method="post" action="/api/v1/oauth/cli/device/approve">
<label>{escape(label)} <input name="user_code" value="{escape(user_code)}" required></label>
<input type="hidden" name="confirm" value="yes">
<button type="submit">{escape(button)}</button>
</form>
</main>
</body>
</html>"""


def _check_authorize(
    response_type: str,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    method: str,
    scope: str,
) -> None:
    if response_type != "code" or client_id != CLIENT_ID or method != "S256":
        raise HTTPException(status_code=400, detail="CLI login requires an authorization code and PKCE S256.")
    if not state or not code_challenge or not _loopback_redirect(redirect_uri):
        raise HTTPException(status_code=400, detail="The callback must be loopback HTTP with a state.")
    if scope:
        normalise_scopes([item.strip() for item in scope.split(",") if item.strip()])


_SCOPE_COPY = {
    "zh": {
        "docs:read": ("读取文档", "查看知识库里的正文"),
        "tree:read": ("浏览目录", "查看大纲和文件列表"),
        "search:read": ("检索", "搜索当前和历史快照"),
        "time_travel:read": ("查看历史", "按时间读取过去的版本"),
        "ingest:write": ("写入", "新增和更新文档"),
        "docs:delete": ("删除", "软删除文档"),
    },
    "en": {
        "docs:read": ("Read documents", "Open text stored in this workspace"),
        "tree:read": ("Browse the outline", "List files and the document tree"),
        "search:read": ("Search", "Query current and historical snapshots"),
        "time_travel:read": ("Read history", "Open an earlier version"),
        "ingest:write": ("Write", "Add and update documents"),
        "docs:delete": ("Delete", "Soft-delete documents"),
    },
}


def _wants_chinese(request: Request) -> bool:
    language = request.headers.get("accept-language", "")
    return language.lower().startswith("zh")


def _consent_page(
    *,
    tenant_id: str,
    user: dict,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    scope: list[str],
    chinese: bool,
) -> str:
    lang = "zh" if chinese else "en"
    copy = _SCOPE_COPY[lang]
    title = "允许 DeltaRAG 命令行" if chinese else "Allow the DeltaRAG command"
    lead = (
        "命令行会拿到这个工作区的一把 API 密钥。此页面不收集口令。"
        if chinese else
        "The command receives an API key for this workspace. This page does not ask for a secret."
    )
    included = "始终包含" if chinese else "Included"
    optional = "可选" if chinese else "Optional"
    approve = "允许并返回终端" if chinese else "Approve and return to the terminal"
    who = escape(str(user.get("username") or user.get("email") or ""))
    rows = []
    hidden_fixed = []
    for item in scope:
        label, detail = copy.get(item, (item, ""))
        if item in _OPTIONAL:
            rows.append(
                "<label class=\"row choice\">"
                f"<span><strong>{escape(label)}</strong><small>{escape(detail)}</small></span>"
                "<span class=\"switch\"><input type=\"checkbox\" name=\"scope\" "
                f"value=\"{escape(item)}\" checked><i></i></span></label>"
            )
        else:
            hidden_fixed.append(f'<input type="hidden" name="scope" value="{escape(item)}">')
            rows.append(
                "<div class=\"row\">"
                f"<span><strong>{escape(label)}</strong><small>{escape(detail)}</small></span>"
                f"<em>{included}</em></div>"
            )
    if any(item in _OPTIONAL for item in scope):
        rows.insert(
            sum(1 for item in scope if item not in _OPTIONAL),
            f"<p class=\"section\">{optional}</p>",
        )
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@420;520;640&amp;display=swap">
<style>
  :root {{
    color-scheme: light;
    --canvas: oklch(0.985 0.002 260);
    --card: #fff;
    --ink: oklch(0.165 0.01 260);
    --muted: oklch(0.48 0.012 260);
    --line: oklch(0.9 0.004 260);
    --accent: oklch(0.52 0.19 258);
    --accent-ink: #fff;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    background:
      radial-gradient(900px 420px at 15% -10%, oklch(0.94 0.03 258), transparent 60%),
      var(--canvas);
    color: var(--ink);
    font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }}
  main {{
    width: min(460px, calc(100% - 32px));
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 18px;
    box-shadow: 0 24px 60px oklch(0.2 0.02 260 / 0.08);
    padding: 28px;
  }}
  .brand {{ display: flex; gap: 12px; align-items: center; }}
  .mark {{
    width: 36px; height: 36px; border-radius: 10px;
    display: grid; place-items: center;
    background: oklch(0.165 0.01 260); color: white;
  }}
  h1 {{ margin: 18px 0 8px; font-size: 22px; letter-spacing: -0.03em; }}
  .who {{ margin: 0 0 8px; color: var(--muted); font-size: 13px; }}
  .lead {{ margin: 0 0 18px; line-height: 1.5; }}
  .row {{
    display: flex; justify-content: space-between; align-items: center; gap: 16px;
    padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; margin-bottom: 8px;
  }}
  .row strong {{ display: block; font-size: 14px; }}
  .row small {{ display: block; margin-top: 2px; color: var(--muted); }}
  .row em {{ font-style: normal; font-size: 12px; color: var(--muted); }}
  .section {{ margin: 14px 0 8px; font-size: 12px; letter-spacing: 0.04em; color: var(--muted); }}
  .switch {{ position: relative; width: 42px; height: 24px; flex: none; }}
  .switch input {{ position: absolute; opacity: 0; }}
  .switch i {{
    position: absolute; inset: 0; border-radius: 999px; background: oklch(0.88 0.004 260);
    transition: background .15s ease;
  }}
  .switch i::after {{
    content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px;
    border-radius: 50%; background: white; box-shadow: 0 1px 2px oklch(0.2 0.02 260 / 0.25);
    transition: transform .15s ease;
  }}
  .switch input:checked + i {{ background: var(--accent); }}
  .switch input:checked + i::after {{ transform: translateX(18px); }}
  .switch input:focus-visible + i {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
  button {{
    width: 100%; margin-top: 16px; height: 42px; border: 0; border-radius: 12px;
    background: var(--accent); color: var(--accent-ink); font: 640 14px/1 Inter, sans-serif;
    cursor: pointer;
  }}
  button:hover {{ filter: brightness(1.05); }}
</style>
</head>
<body>
<main>
  <div class="brand">
    <span class="mark" aria-hidden="true">
      <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
        <path d="M3 14 L9 3 L15 14" stroke="white" stroke-width="1.4"/>
        <path d="M1 9 H7" stroke="white" stroke-width="1.2"/>
        <path d="M11 8.2 L17 6" stroke="#7eb6ff" stroke-width="1.2"/>
        <path d="M11 10 L17 10" stroke="#f2c14e" stroke-width="1.2"/>
        <path d="M11 11.8 L17 14" stroke="#ef7d6a" stroke-width="1.2"/>
      </svg>
    </span>
    <strong>DeltaRAG</strong>
  </div>
  <h1>{title}</h1>
  <p class="who">{who} · {escape(tenant_id)}</p>
  <p class="lead">{lead}</p>
  <form method="post" action="/api/v1/oauth/cli/authorize">
    <input type="hidden" name="redirect_uri" value="{escape(redirect_uri)}">
    <input type="hidden" name="state" value="{escape(state)}">
    <input type="hidden" name="code_challenge" value="{escape(code_challenge)}">
    {"".join(hidden_fixed)}
    {"".join(rows)}
    <button type="submit" name="confirm" value="yes">{approve}</button>
  </form>
</main>
</body>
</html>
"""
