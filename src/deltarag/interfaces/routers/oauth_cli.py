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
import threading
import time
from html import escape
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from deltarag.engine.api_keys import account_allows_scope, looks_like_api_key, normalise_scopes
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess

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
_codes: dict[str, dict] = {}
_lock = threading.Lock()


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


def _purge_expired() -> None:
    now = time.monotonic()
    for code, row in list(_codes.items()):
        if row["expires"] <= now:
            _codes.pop(code, None)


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
        with _lock:
            _purge_expired()
            _codes[code] = {
                "user_id": user["user_id"],
                "tenant_id": tenant_id,
                "redirect_uri": redirect_uri,
                "challenge": code_challenge,
                "scopes": granted,
                "state": state,
                "expires": time.monotonic() + _CODE_TTL,
            }
        parsed = urlsplit(redirect_uri)
        query = urlencode({"code": code, "state": state})
        location = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", query, ""))
        return RedirectResponse(location, status_code=302)

    @router.post("/api/v1/oauth/cli/token")
    async def token(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="The token request must be a JSON object.")
        if body.get("client_id") != CLIENT_ID or body.get("grant_type") not in {None, "authorization_code"}:
            raise HTTPException(status_code=400, detail="Unknown CLI client.")
        code = str(body.get("code") or "")
        verifier = str(body.get("code_verifier") or "")
        redirect_uri = str(body.get("redirect_uri") or "")
        state = str(body.get("state") or "")
        with _lock:
            _purge_expired()
            row = _codes.pop(code, None)
        if row is None:
            raise HTTPException(status_code=400, detail="The authorization code is unknown or expired.")
        if not state or not hmac.compare_digest(state, row["state"]):
            raise HTTPException(status_code=400, detail="The login state did not match.")
        if redirect_uri != row["redirect_uri"] or _challenge(verifier) != row["challenge"]:
            raise HTTPException(status_code=400, detail="The PKCE verifier or callback did not match.")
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
        await svc.revoke_api_key(key["key_id"], key["tenant_id"])
        return {"revoked": True}

    return router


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


def _consent_page(*, tenant_id: str, user: dict, redirect_uri: str, state: str, code_challenge: str, scope: list[str]) -> str:
    checks = []
    for item in scope:
        if item in _OPTIONAL:
            checks.append(
                f'<label><input type="checkbox" name="scope" value="{escape(item)}" checked>'
                f'{escape(item)}</label>'
            )
    hidden_fixed = "".join(
        f'<input type="hidden" name="scope" value="{escape(item)}">'
        for item in scope if item not in _OPTIONAL
    )
    return f"""<!doctype html>
<title>DeltaRAG CLI</title>
<h1>Allow the DeltaRAG CLI</h1>
<p>{escape(str(user.get("username") or user.get("email") or ""))} · {escape(tenant_id)}</p>
<p>The CLI will receive an API key for this workspace. This page does not collect a credential.</p>
<form method="post" action="/api/v1/oauth/cli/authorize">
<input type="hidden" name="redirect_uri" value="{escape(redirect_uri)}">
<input type="hidden" name="state" value="{escape(state)}">
<input type="hidden" name="code_challenge" value="{escape(code_challenge)}">
{hidden_fixed}
{"".join(checks)}
<button type="submit" name="confirm" value="yes">Approve</button>
</form>
"""
