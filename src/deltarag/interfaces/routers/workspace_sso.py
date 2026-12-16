"""Browser and settings routes for optional enterprise workspace OIDC."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, SecretStr

from deltarag import workspace_oidc as oidc
from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import load_identity
from deltarag.interfaces.deps import RequestAccess
from deltarag.workspace_sso import FLOW_TTL, Purpose, SSOConflict, WorkspaceSSO

logger = logging.getLogger(__name__)
CALLBACK = "/api/v1/auth/sso/callback"
FLOW_COOKIE = "deltarag_sso_attempt"
_PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class _SSORoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def validate(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default error can echo a malformed secret, code or invitation.
                raise HTTPException(422, "Invalid enterprise SSO request.", headers=_PRIVATE) from None

        return validate


class SsoOptions(BaseModel):
    display_name: str = Field(default="", max_length=40)
    scopes: str = Field(default="openid email", max_length=200)
    auth_method: Literal["auto", "client_secret_basic", "client_secret_post"] = "auto"
    prompt: Literal["", "login", "select_account", "consent"] = ""
    email_claim: str = Field(default="email", max_length=64)
    username_claim: str = Field(default="", max_length=64)
    allowed_domains: list[str] = Field(default_factory=list, max_length=20)
    require_email_verified: bool = True
    force_sso: bool = False
    admins_keep_password: bool = True


class SsoSettings(BaseModel):
    revision: str = Field(default="", max_length=80)
    issuer: str = Field(min_length=1, max_length=2048)
    client_id: str = Field(min_length=1, max_length=256)
    client_secret: SecretStr = Field(default=SecretStr(""), max_length=4096)
    options: SsoOptions = Field(default_factory=SsoOptions)


class SsoEnable(BaseModel):
    revision: str = Field(min_length=1, max_length=80)
    enabled: bool


async def _public_origin(svc: DeltaRAGService) -> str:
    """Only the existing operator-configured Studio public URL controls the callback."""
    value = (await load_identity(svc.storage)).get("public_base_url", "").strip()
    try:
        url = httpx.URL(value)
        parts = urlsplit(value)
        if (
            not url.host or url.userinfo or parts.path not in {"", "/"}
            or "?" in value or "#" in value or any(char.isspace() or ord(char) < 32 for char in value)
            or (url.scheme != "https" and not (
                url.scheme == "http" and url.host in {"127.0.0.1", "::1", "localhost"}
                and svc.cfg.server.is_loopback_bound()
            ))
        ):
            return ""
        return str(url).rstrip("/")
    except (httpx.InvalidURL, ValueError):
        return ""


def _need_origin(base: str, request: Request | None = None) -> None:
    if not base:
        raise oidc.OIDCError("Set Studio's Public Base URL before using enterprise SSO.")
    if request is not None and request.headers.get("origin") != base:
        raise PermissionError("Use the configured Studio origin to change enterprise SSO.")


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PermissionError):
        return HTTPException(403, str(exc), headers=_PRIVATE)
    if isinstance(exc, KeyError):
        return HTTPException(404, str(exc.args[0]), headers=_PRIVATE)
    if isinstance(exc, SSOConflict):
        return HTTPException(409, str(exc), headers=_PRIVATE)
    return HTTPException(400, str(exc), headers=_PRIVATE)


def _error(target: str, exc: Exception) -> RedirectResponse:
    message = str(exc.args[0]) if isinstance(exc, KeyError) else str(exc)
    return RedirectResponse(
        f"{target}?oauth_error={quote(message, safe='')}", status_code=303, headers=_PRIVATE,
    )


def _browser_cookie(response: JSONResponse | RedirectResponse, browser: str, base: str) -> None:
    response.set_cookie(
        FLOW_COOKIE, browser, path=CALLBACK, max_age=int(FLOW_TTL.total_seconds()),
        httponly=True, samesite="lax", secure=base.startswith("https://"),
    )


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter(route_class=_SSORoute)
    store = WorkspaceSSO(svc.rbac, svc.secret_box)
    settings_url = "/api/v1/tenants/{tenant_id}/sso"

    def session(request: Request) -> str:
        return access.extract_session_token(request) or ""

    def view_payload(data: dict, base: str, tenant_id: str) -> JSONResponse:
        return JSONResponse(
            {
                **data,
                "callback_url": base + CALLBACK if base and data["can_manage"] else "",
                "login_url": f"{base}/api/v1/auth/sso/{quote(tenant_id, safe='')}/start"
                if base and data["enabled"] else "",
            },
            headers=_PRIVATE,
        )

    @router.get(settings_url)
    async def get_settings(tenant_id: str, request: Request) -> JSONResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        try:
            data = await store.view(tenant_id, session(request))
        except (PermissionError, KeyError) as exc:
            raise _http_error(exc) from exc
        return view_payload(data, await _public_origin(svc), tenant_id)

    @router.put(settings_url)
    async def save_settings(tenant_id: str, request: Request, body: SsoSettings) -> JSONResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        base = await _public_origin(svc)
        try:
            _need_origin(base, request)
            client_id = body.client_id.strip()
            if not client_id:
                raise oidc.OIDCError("A Client ID is required.")
            data = await store.save(
                tenant_id, session(request), issuer=oidc.validate_issuer(body.issuer), client_id=client_id,
                secret=body.client_secret.get_secret_value(), revision=body.revision,
                options=body.options.model_dump(),
            )
        except (PermissionError, KeyError, oidc.OIDCError) as exc:
            raise _http_error(exc) from exc
        logger.info("Enterprise SSO draft changed for workspace %s", tenant_id)
        return view_payload(data, base, tenant_id)

    @router.post(settings_url + "/enabled")
    async def set_enabled(tenant_id: str, request: Request, body: SsoEnable) -> JSONResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        base = await _public_origin(svc)
        try:
            _need_origin(base, request)
            data = await store.set_enabled(
                tenant_id, session(request), revision=body.revision, enabled=body.enabled,
            )
        except (PermissionError, KeyError, oidc.OIDCError) as exc:
            raise _http_error(exc) from exc
        logger.info("Enterprise SSO optional sign-in set to %s for workspace %s", body.enabled, tenant_id)
        return view_payload(data, base, tenant_id)

    async def begin(
        *, tenant_id: str, purpose: Purpose, request: Request, base: str, invite: str = "",
    ) -> tuple[str, str]:
        flow, config, state, browser = await store.begin(
            tenant_id, session(request), purpose=purpose, redirect_uri=base + CALLBACK, invite=invite,
        )
        chosen = config.get("options") if isinstance(config.get("options"), dict) else {}
        provider = await oidc.discover(config["issuer"], str(chosen.get("auth_method") or "auto"))
        url = oidc.authorize_url(
            provider, client_id=config["client_id"], redirect_uri=flow["redirect_uri"],
            state=state, nonce=flow["nonce"], verifier=flow["verifier"],
            prompt_login=purpose in {"test", "bind"},
            scope=str(chosen.get("scopes") or "openid email"),
            prompt=str(chosen.get("prompt") or ""),
        )
        return url, browser

    @router.post(settings_url + "/{purpose}")
    async def begin_signed_in(
        tenant_id: str, purpose: Literal["test", "bind"], request: Request,
    ) -> JSONResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        base = await _public_origin(svc)
        try:
            _need_origin(base, request)
            url, browser = await begin(tenant_id=tenant_id, purpose=purpose, request=request, base=base)
        except (PermissionError, KeyError, oidc.OIDCError) as exc:
            raise _http_error(exc) from exc
        response = JSONResponse({"authorization_url": url}, headers=_PRIVATE)
        _browser_cookie(response, browser, base)
        return response

    async def begin_login(tenant_id: str, request: Request, invite: str = "") -> RedirectResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        base = await _public_origin(svc)
        try:
            _need_origin(base)
            url, browser = await begin(tenant_id=tenant_id, purpose="login", request=request, base=base, invite=invite)
        except (PermissionError, KeyError, oidc.OIDCError) as exc:
            return _error("/login", exc)
        response = RedirectResponse(url, status_code=303, headers=_PRIVATE)
        _browser_cookie(response, browser, base)
        return response

    @router.get("/api/v1/auth/sso/invitation/start")
    async def begin_invited_login(request: Request, invite: str = Query(min_length=1, max_length=180)) -> RedirectResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        tenant_id = await store.tenant_for_invite(invite)
        if not tenant_id:
            return _error("/login", PermissionError("This invitation is not available for SSO."))
        return await begin_login(tenant_id, request, invite)

    @router.get("/api/v1/auth/sso/{tenant_id}/start")
    async def start_login(tenant_id: str, request: Request) -> RedirectResponse:
        return await begin_login(tenant_id, request)

    @router.get(CALLBACK)
    async def callback(
        request: Request, state: str = Query(default="", max_length=128),
        code: str = Query(default="", max_length=4096), error: str = Query(default="", max_length=128),
        iss: str = Query(default="", max_length=2048),
    ) -> RedirectResponse:
        reject_in_demo_mode(svc, "Enterprise SSO")
        base = await _public_origin(svc)
        failure = "/login"
        consumed = False
        try:
            _need_origin(base)
            flow, config = await store.take(
                state, request.cookies.get(FLOW_COOKIE, ""), session(request), base + CALLBACK,
            )
            consumed = True
            if flow["purpose"] in {"test", "bind"}:
                failure = "/settings/profile"
            if error or not code or (iss and iss != config["issuer"]):
                raise oidc.OIDCError("The configured identity provider did not complete this sign-in.")
            provider = await oidc.discover(
                config["issuer"], str((config.get("options") or {}).get("auth_method") or "auto"),
            )
            try:
                secret = json.loads(svc.secret_box.decrypt(config["secret"]))
                if not isinstance(secret, str) or not secret:
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise oidc.OIDCError("The configured client secret could not be read. Save the settings again.") from exc
            claims = await oidc.exchange(
                provider, client_id=config["client_id"], client_secret=secret, code=code,
                redirect_uri=flow["redirect_uri"], verifier=flow["verifier"], nonce=flow["nonce"],
            )
            token = await store.finish(flow, session(request), claims)
            destination = {
                "test": "/settings/profile?sso_tested=1",
                "bind": "/settings/profile?linked=enterprise-sso",
                "login": "/overview",
            }[flow["purpose"]]
            response = RedirectResponse(destination, status_code=303, headers=_PRIVATE)
            if token:
                response.set_cookie(
                    SESSION_COOKIE_NAME, token, max_age=86400, httponly=True,
                    samesite="lax", secure=base.startswith("https://"),
                )
            logger.info("Enterprise SSO %s completed for workspace %s", flow["purpose"], flow["tenant_id"])
        except (PermissionError, KeyError, oidc.OIDCError) as exc:
            response = _error(failure, exc)
        if consumed:
            response.delete_cookie(
                FLOW_COOKIE, path=CALLBACK, httponly=True, samesite="lax", secure=base.startswith("https://"),
            )
        return response

    return router
