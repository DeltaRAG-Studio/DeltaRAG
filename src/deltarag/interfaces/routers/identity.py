from __future__ import annotations

import asyncio
import binascii
import hmac
import logging
import re
import secrets
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse, urlsplit

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from fastapi.routing import APIRoute

from deltarag.access_moderation import AccessBlocked
from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.engine.demo_mode import client_ip_from_request, reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import (
    IDENTITY_CONFIG_KEY,
    WEBAUTHN_CHALLENGE_KEY,
    apply_identity_update,
    authorize_url,
    exchange_oauth,
    load_identity,
    load_identity_version,
    provider_ready,
    public_identity,
    public_providers,
    render_invite_email,
    render_reset_email,
    render_verification_email,
    send_email,
)
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.request_origin import resolve_request_origin
from deltarag.interfaces.requests import (
    IdentityConfigUpdate,
    PasskeyVerifyRequest,
    PasswordResetConfirmRequest,
    PasswordResetSendRequest,
    ResendVerificationRequest,
    SmtpTestRequest,
    VerifyEmailRequest,
)
from deltarag.mail_templates import render_smtp_test_email
from deltarag.platform_oauth import (
    OAUTH_EXCHANGE_SLOTS,
    OAUTH_EXCHANGE_TIMEOUT_SECONDS,
    OAUTH_FLOW_TTL_SECONDS,
    digest,
    exchange_custom_oauth,
    flow_source,
    new_oauth_state,
    pkce_challenge,
    provider_revision,
    update_oauth_flow,
    valid_browser_token,
    validate_custom_destinations,
)
from deltarag.webauthn import (
    b64url_decode,
    b64url_encode,
    check_client_data,
    client_data,
    parse_authenticator_data,
    rp_id_hash,
    validate_cose_key,
    verify_assertion,
)


def _origin(svc: DeltaRAGService, request: Request, config: dict[str, Any]) -> str:
    return resolve_request_origin(
        request, configured_base_url=config.get("public_base_url", ""),
        trusted_proxy_ips=svc.cfg.server.trusted_proxy_ips,
    )


def _passkey_origin(svc: DeltaRAGService, request: Request, config: dict[str, Any]) -> str:
    public_url = urlsplit(_origin(svc, request, config))
    # Browser clientDataJSON contains a web origin, with no application path.
    host = public_url.netloc
    if (public_url.scheme, public_url.port) in {("https", 443), ("http", 80)}:
        host = host.rsplit(":", 1)[0]
    return f"{public_url.scheme}://{host.lower()}"


def _rp_id(origin: str) -> str:
    return urlparse(origin).hostname or "localhost"


def _cookie(response: RedirectResponse | Any, svc: DeltaRAGService, token: str, *, remember: bool = True) -> None:
    max_age = (svc.cfg.auth.session_ttl_hours if remember else 24) * 3600
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=svc.cfg.server.resolved_cookie_secure(),
        max_age=max_age,
    )


def _flow_cookie(provider: str, origin: str, svc: DeltaRAGService) -> tuple[str, bool]:
    secure = urlsplit(origin).scheme == "https" or svc.cfg.server.resolved_cookie_secure()
    return ("__Host-" if secure else "") + f"deltarag-oauth-{provider}", secure


def _same_origin_navigation(request: Request, base: str) -> bool:
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site == "same-origin"
    referrer = urlsplit(request.headers.get("origin") or request.headers.get("referer") or "")
    origin = urlsplit(base)
    return bool(referrer.netloc and (referrer.scheme, referrer.netloc) == (origin.scheme, origin.netloc))


def _oauth_error(message: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"/login?oauth_error={quote(message)}", status_code=302, headers={"Cache-Control": "no-store"},
    )


_CHALLENGES_PER_SOURCE = 16
_CHALLENGES_PER_BUCKET = 96


def _new_challenge(svc: DeltaRAGService, request: Request) -> tuple[str, str]:
    source = flow_source(client_ip_from_request(request, svc.cfg.server.trusted_proxy_ips))
    # The first base64url character selects one of 64 CAS rows. Keep 32 random bytes.
    return b64url_encode(bytes.fromhex(source[:2]) + secrets.token_bytes(32)), source


async def _update_challenge(
    svc: DeltaRAGService, challenge: str, replacement: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if re.fullmatch(r"[A-Za-z0-9_-]{44}", challenge):
        bucket = f"{WEBAUTHN_CHALLENGE_KEY}:{challenge[0]}"
    elif replacement is None and re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge):
        # Drain pre-upgrade challenges during their five-minute lifetime.
        bucket = WEBAUTHN_CHALLENGE_KEY
    else:
        return None
    for _ in range(8):
        row = await svc.storage.get_setting(bucket)
        state, version = row if row else ({}, None)
        now = datetime.now(UTC).isoformat()
        current = {
            key: value for key, value in state.items()
            if isinstance(value, dict) and str(value.get("expires_at") or "") > now
        }
        if replacement is None:
            payload = current.pop(challenge, None)
            if payload is None:
                return None
        else:
            if len(current) >= _CHALLENGES_PER_BUCKET or sum(
                item.get("source") == replacement["source"] for item in current.values()
            ) >= _CHALLENGES_PER_SOURCE:
                raise HTTPException(status_code=429, detail="Too many pending passkey challenges.")
            current[challenge] = payload = replacement
        if await svc.storage.compare_and_put_setting(bucket, current, version):
            return payload
    raise HTTPException(status_code=409, detail="Passkey challenge was updated concurrently. Try again.")


class _PasskeyVerifyRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def verify(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(status_code=400, detail="Invalid passkey verification payload.") from exc

        return verify


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()
    exchanges = asyncio.Semaphore(OAUTH_EXCHANGE_SLOTS)
    verify_router = APIRouter(route_class=_PasskeyVerifyRoute)

    @router.get("/api/v1/auth/providers")
    async def auth_providers() -> dict[str, Any]:
        if svc.cfg.demo.enabled:
            return {
                "github": False,
                "google": False,
                "passkey": False,
                "email_verification": False,
                "password_reset": False,
                "custom": [],
            }
        config = await load_identity(svc.storage)
        return public_providers(config)

    @router.get("/api/v1/identity/config")
    async def get_identity_config(request: Request) -> dict[str, Any]:
        await access.require_settings_access(request)
        config = await load_identity(svc.storage)
        return public_identity(config, base_url=_origin(svc, request, config))

    @router.put("/api/v1/identity/config")
    async def put_identity_config(req: IdentityConfigUpdate, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Identity provider configuration")
        await access.require_settings_access(request)
        current, version = await load_identity_version(svc.storage)
        try:
            updated = apply_identity_update(current, req.model_dump())
            if "custom" in req.oauth:
                old = {row["id"]: row for row in current["oauth"]["custom"]}
                await asyncio.gather(*(
                    validate_custom_destinations(item) for item in updated["oauth"]["custom"]
                    if item["enabled"] and item != old.get(item["id"])
                ))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not await svc.storage.compare_and_put_setting(IDENTITY_CONFIG_KEY, updated, version):
            raise HTTPException(status_code=409, detail="Identity settings changed. Reload and try again.")
        return public_identity(updated, base_url=_origin(svc, request, updated))

    @router.post("/api/v1/identity/smtp/test")
    async def test_smtp(req: SmtpTestRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "SMTP email testing")
        user = await access.require_admin_user(request)
        config = await load_identity(svc.storage)
        effective = config
        if req.smtp is not None:
            if not (req.smtp.host or "").strip() or not (req.smtp.from_address or "").strip():
                raise HTTPException(
                    status_code=400, detail="Enter SMTP host and sender address to test."
                )
            effective = apply_identity_update(
                config, {"smtp": req.smtp.model_dump(exclude_unset=True)}
            )
            effective["smtp"]["enabled"] = True
        target = req.to.strip() or (user or {}).get("email") or ""
        if "@" not in target:
            raise HTTPException(status_code=400, detail="Enter an address to receive the test message.")
        subject, text, html = render_smtp_test_email(
            studio_url=f"{_origin(svc, request, effective)}/login"
        )
        try:
            await send_email(effective, to=target, subject=subject, text=text, html=html)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "to": target}

    @router.post("/api/v1/auth/verify-email")
    async def verify_email(req: VerifyEmailRequest) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Email verification")
        try:
            user, token = await svc.rbac.verify_email(req.token)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        response_body = {"user": user, "token": token}
        from fastapi.responses import JSONResponse

        response = JSONResponse(response_body)
        _cookie(response, svc, token)
        return response

    @router.post("/api/v1/auth/resend-verification")
    async def resend_verification(req: ResendVerificationRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Email verification")
        config = await load_identity(svc.storage)
        try:
            raw = await svc.rbac.resend_verification(req.email)
        except PermissionError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        if raw and config["smtp"]["enabled"]:
            base = _origin(svc, request, config)
            subject, text, html = render_verification_email(
                username=req.email.split("@", 1)[0],
                verify_url=f"{base}/login?verify={quote(raw)}",
            )
            try:
                await send_email(config, to=req.email.strip().lower(), subject=subject, text=text, html=html)
            except Exception:
                logging.getLogger(__name__).warning("Verification email could not be resent", exc_info=True)
        return {"ok": True, "cooldown": 60}

    @router.get("/api/v1/auth/oauth/{provider}/start")
    async def oauth_start(
        provider: str, request: Request, mode: str = "login",
    ) -> RedirectResponse:
        reject_in_demo_mode(svc, "OAuth sign-in")
        if not svc.cfg.server.is_loopback_bound() and not (
            await svc.rbac.get_status(access.extract_session_token(request))
        )["initialized"]:
            raise HTTPException(status_code=401, detail="Create the first administrator before using OAuth.")
        config = await load_identity(svc.storage)
        try:
            item = provider_ready(config, provider)
            base = _origin(svc, request, config)
            custom = provider.startswith("oc_")
            origin = urlsplit(base)
            if custom and origin.scheme != "https" and not (
                origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError("Custom OAuth requires an HTTPS public URL, except on loopback.")
            cookie, secure = _flow_cookie(provider, base, svc)
            browser = request.cookies.get(cookie, "")
            if not valid_browser_token(browser):
                browser = secrets.token_urlsafe(32)

            state, source = new_oauth_state(client_ip_from_request(request, svc.cfg.server.trusted_proxy_ips))
            flow = {
                "source": source,
                "provider": provider,
                "revision": provider_revision(item),
                "browser": digest(browser),
                "redirect_uri": f"{base}/api/v1/auth/oauth/{provider}/callback",
                "expires": int(datetime.now(UTC).timestamp()) + OAUTH_FLOW_TTL_SECONDS,
                "nonce": secrets.token_urlsafe(24) if custom and "openid" in item["scopes"].split() else "",
                "verifier": secrets.token_urlsafe(32) if custom else "",
                "bind_uid": "",
                "bind_session": "",
                "invite": "",
                "join": "",
            }
            if mode == "bind":
                if not _same_origin_navigation(request, base):
                    raise PermissionError("Start account linking from Profile.")
                session = access.extract_session_token(request) or ""
                if custom:
                    flow["bind_uid"] = await svc.rbac.recent_oauth_binding_user(session)
                else:
                    user = await svc.rbac.resolve_session(session)
                    if not user:
                        raise PermissionError("Sign in before linking an account.")
                    flow["bind_uid"] = user["user_id"]
                flow["bind_session"] = digest(session)
            else:
                flow["invite"] = (request.query_params.get("invite") or "").strip()[:180]
                flow["join"] = (request.query_params.get("join") or "").strip()[:180]
            if await update_oauth_flow(svc.storage, state, flow=flow) is None:
                raise ValueError("OAuth sign-in is busy. Try again shortly.")
            response = RedirectResponse(
                url=authorize_url(
                    provider=provider, client_id=item["client_id"], redirect_uri=flow["redirect_uri"],
                    state=state, authorize_endpoint=str(item.get("authorize_url") or ""),
                    scopes=str(item.get("scopes") or ""), nonce=flow["nonce"],
                    code_challenge=pkce_challenge(flow["verifier"]) if custom else "",
                ),
                status_code=302,
            )
            response.set_cookie(
                cookie, browser, max_age=OAUTH_FLOW_TTL_SECONDS, secure=secure,
                httponly=True, samesite="lax", path="/",
            )
            response.headers["Cache-Control"] = "no-store"
            return response
        except (ValueError, PermissionError) as exc:
            return _oauth_error(str(exc))

    @router.get("/api/v1/auth/oauth/{provider}/callback")
    async def oauth_callback(
        provider: str, request: Request, code: str = "", state: str = "", error: str = "",
    ) -> RedirectResponse:
        reject_in_demo_mode(svc, "OAuth sign-in")
        if not re.fullmatch(r"[0-9a-f]{32}", state) or len(code) > 4096:
            return _oauth_error("Start the sign-in again.")
        config = await load_identity(svc.storage)
        try:
            item = provider_ready(config, provider)
            base = _origin(svc, request, config)
            cookie, _ = _flow_cookie(provider, base, svc)
            browser = request.cookies.get(cookie, "")
            if not valid_browser_token(browser):
                raise ValueError("Start the sign-in again in the same browser.")
            revision = provider_revision(item)
            redirect_uri = f"{base}/api/v1/auth/oauth/{provider}/callback"
            flow = await update_oauth_flow(svc.storage, state, binding={
                "provider": provider, "browser": digest(browser), "revision": revision,
                "redirect_uri": redirect_uri,
            })
            if flow is None:
                raise ValueError("This sign-in has expired or was already used. Start again.")
            if error or not code:
                raise ValueError("The identity provider did not complete sign-in.")
            custom = provider.startswith("oc_")
            session = ""
            if flow["bind_uid"]:
                session = access.extract_session_token(request) or ""
                user = await svc.rbac.resolve_session(session)
                if (
                    digest(session) != flow["bind_session"]
                    or not user or user["user_id"] != flow["bind_uid"]
                ):
                    raise PermissionError("Your session changed. Start account linking again.")
                if custom:
                    await svc.rbac.recent_oauth_binding_user(session)
            if exchanges.locked():
                raise ValueError("OAuth sign-in is busy. Start again shortly.")
            async with exchanges, asyncio.timeout(OAUTH_EXCHANGE_TIMEOUT_SECONDS):
                if custom:
                    profile = await exchange_custom_oauth(
                        item, code=code, redirect_uri=redirect_uri, nonce=flow["nonce"],
                        verifier=flow["verifier"],
                    )
                else:
                    profile = await exchange_oauth(
                        provider=provider, client_id=item["client_id"], client_secret=item["client_secret"],
                        code=code, redirect_uri=redirect_uri,
                    )
            if provider_revision(provider_ready(await load_identity(svc.storage), provider)) != revision:
                raise ValueError("The provider configuration changed. Start the sign-in again.")
            _user, token = await svc.rbac.complete_oauth(
                provider=provider, subject=profile["subject"], email=profile["email"],
                username=profile["username"], avatar_url=profile.get("avatar_url") or "",
                bind_user_id=flow["bind_uid"] or None, bind_session_token=session,
                custom_email_verified=profile.get("email_verified") is True,
                invite_token=flow["invite"], join_token=flow["join"],
            )
        except (ValueError, PermissionError) as exc:
            return _oauth_error(str(exc))
        except Exception as exc:
            logging.getLogger(__name__).warning("OAuth sign-in failed (%s)", type(exc).__name__)
            return _oauth_error("The identity provider sign-in did not complete. Start again.")
        destination = "/settings/profile?linked=" + provider if flow["bind_uid"] else "/overview"
        response = RedirectResponse(url=destination, status_code=302)
        response.headers["Cache-Control"] = "no-store"
        _cookie(response, svc, token)
        return response

    @router.delete("/api/v1/auth/oauth/{provider}")
    async def oauth_unlink(provider: str, request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            user = await svc.rbac.unlink_oauth(token, provider)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"user": user}

    @router.post("/api/v1/auth/passkeys/register/options")
    async def passkey_register_options(request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Passkey registration")
        token = access.extract_session_token(request)
        user = await svc.rbac.resolve_session(token) if token else None
        if not user:
            raise HTTPException(status_code=401, detail="Authentication required.")
        origin = _passkey_origin(svc, request, await load_identity(svc.storage))
        challenge, source = _new_challenge(svc, request)
        await _update_challenge(
            svc,
            challenge,
            {
                "source": source,
                "kind": "register",
                "user_id": user["user_id"],
                "origin": origin,
                "rp_id": _rp_id(origin),
                "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            },
        )
        return {
            "challenge": challenge,
            "rp": {"name": "DeltaRAG", "id": _rp_id(origin)},
            "user": {
                "id": b64url_encode(user["user_id"].encode("utf-8")),
                "name": user["email"],
                "displayName": user["username"],
            },
            "pubKeyCredParams": [
                {"type": "public-key", "alg": -7},
                {"type": "public-key", "alg": -257},
            ],
            "timeout": 60000,
            "attestation": "none",
            "authenticatorSelection": {
                "residentKey": "preferred",
                "userVerification": "preferred",
            },
            "excludeCredentials": [
                {"type": "public-key", "id": item["credential_id"]}
                for item in user.get("passkeys") or []
            ],
        }

    @verify_router.post("/api/v1/auth/passkeys/register/verify")
    async def passkey_register_verify(req: PasskeyVerifyRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Passkey registration")
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            client_raw = b64url_decode(req.response.get("clientDataJSON") or "")
            attestation = b64url_decode(req.response.get("attestationObject") or "")
            data = client_data(client_raw)
            challenge = str(data.get("challenge") or "")
            stored = await _update_challenge(svc, challenge)
            if not stored or stored.get("kind") != "register":
                raise ValueError("This passkey registration has expired. Try again.")
            session_user = await svc.rbac.resolve_session(token)
            if not session_user or session_user["user_id"] != stored.get("user_id"):
                raise PermissionError("Authentication required.")
            check_client_data(
                data,
                expected_type="webauthn.create",
                challenge=challenge,
                origin=str(stored["origin"]),
            )
            attested = cbor_attestation(attestation)
            parsed = parse_authenticator_data(attested)
            if not parsed["credential_id"] or not parsed["cose_key"]:
                raise ValueError("The authenticator did not return a passkey.")
            if not hmac_rp(parsed["rp_id_hash"], str(stored["rp_id"])):
                raise ValueError("Passkey relying party does not match this site.")
            if not (parsed["flags"] & 0x01):
                raise ValueError("Passkey user presence was not confirmed.")
            validate_cose_key(parsed["cose_key"])
            user = await svc.rbac.add_passkey(
                token,
                credential_id=b64url_encode(parsed["credential_id"]),
                cose_key_b64=b64url_encode(parsed["cose_key"]),
                sign_count=int(parsed["sign_count"]),
                name=req.name,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except (TypeError, ValueError, binascii.Error) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"user": user}

    @router.post("/api/v1/auth/passkeys/login/options")
    async def passkey_login_options(request: Request) -> dict[str, Any]:
        origin = _passkey_origin(svc, request, await load_identity(svc.storage))
        challenge, source = _new_challenge(svc, request)
        await _update_challenge(
            svc,
            challenge,
            {
                "source": source,
                "kind": "login",
                "origin": origin,
                "rp_id": _rp_id(origin),
                "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
            },
        )
        return {
            "challenge": challenge,
            "timeout": 60000,
            "rpId": _rp_id(origin),
            "userVerification": "preferred",
        }

    @verify_router.post("/api/v1/auth/passkeys/login/verify")
    async def passkey_login_verify(req: PasskeyVerifyRequest) -> Any:
        try:
            client_raw = b64url_decode(req.response.get("clientDataJSON") or "")
            auth_data = b64url_decode(req.response.get("authenticatorData") or "")
            signature = b64url_decode(req.response.get("signature") or "")
            data = client_data(client_raw)
            challenge = str(data.get("challenge") or "")
            stored = await _update_challenge(svc, challenge)
            if not stored or stored.get("kind") != "login":
                raise ValueError("This passkey sign-in has expired. Try again.")
            check_client_data(
                data,
                expected_type="webauthn.get",
                challenge=challenge,
                origin=str(stored["origin"]),
            )
            parsed = parse_authenticator_data(auth_data)
            if not hmac_rp(parsed["rp_id_hash"], str(stored["rp_id"])):
                raise ValueError("Passkey relying party does not match this site.")
            if not (parsed["flags"] & 0x01):
                raise ValueError("Passkey user presence was not confirmed.")
            _user, record = await svc.rbac.passkey_for_login(req.id)
            verify_assertion(
                cose_key=b64url_decode(record["cose_key"]),
                authenticator_data=auth_data,
                client_data_json=client_raw,
                signature=signature,
            )
            user, token = await svc.rbac.finish_passkey_login(req.id, int(parsed["sign_count"]))
        except AccessBlocked as exc:
            raise HTTPException(status_code=403, detail=exc.payload) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (TypeError, ValueError, binascii.Error) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        from fastapi.responses import JSONResponse

        response = JSONResponse({"user": user, "token": token})
        _cookie(response, svc, token)
        return response

    @router.delete("/api/v1/auth/passkeys/{credential_id}")
    async def passkey_delete(credential_id: str, request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            user = await svc.rbac.delete_passkey(token, credential_id)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"user": user}

    @router.post("/api/v1/auth/password-reset/send")
    async def password_reset_send(req: PasswordResetSendRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Password reset")
        config = await load_identity(svc.storage)
        smtp = config["smtp"]
        if not smtp["enabled"] or not smtp.get("allow_password_reset"):
            raise HTTPException(status_code=404, detail="Password reset is not available.")
        try:
            user, code = await svc.rbac.request_password_code(req.account)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        subject, text, html = render_reset_email(username=user.get("username") or "there", code=code)
        try:
            await send_email(config, to=user["email"], subject=subject, text=text, html=html)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"The reset email could not be sent: {exc}") from exc
        return {"ok": True, "cooldown": 60}

    @router.post("/api/v1/auth/password-reset/confirm")
    async def password_reset_confirm(req: PasswordResetConfirmRequest, response: Response) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Password reset")
        config = await load_identity(svc.storage)
        smtp = config["smtp"]
        if not smtp["enabled"] or not smtp.get("allow_password_reset"):
            raise HTTPException(status_code=404, detail="Password reset is not available.")
        try:
            user, token = await svc.rbac.consume_password_code(
                account=req.account,
                code=req.code,
                new_password=req.new_password or None,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except AccessBlocked as exc:
            raise HTTPException(status_code=403, detail=exc.payload) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        _cookie(response, svc, token)
        return {"user": user, "token": token}

    @router.get("/api/v1/auth/oauth/{provider}/icon")
    async def oauth_provider_icon(provider: str) -> Response:
        if not re.fullmatch(r"oc_[a-z0-9]{8,16}", provider):
            raise HTTPException(status_code=404, detail="Icon not found.")
        config = await load_identity(svc.storage)
        item = next((row for row in config["oauth"].get("custom") or [] if row.get("id") == provider), None)
        icon = str((item or {}).get("icon_url") or "")
        if icon.startswith(("https://", "http://")):
            return RedirectResponse(url=icon, status_code=302)
        blob_uri = icon.lstrip("/")
        if not blob_uri.startswith("blobs/"):
            raise HTTPException(status_code=404, detail="Icon not found.")
        try:
            data = await asyncio.to_thread(svc.cas.read_bytes, blob_uri)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not data:
            raise HTTPException(status_code=404, detail="Icon not found.")
        ext = Path(blob_uri).suffix.lower()
        media = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "application/octet-stream")
        return Response(content=data, media_type=media, headers={"Cache-Control": "public, max-age=300"})

    @router.post("/api/v1/identity/oauth-icon")
    async def upload_oauth_icon(request: Request, file: UploadFile = File(...)) -> dict[str, str]:
        await access.require_admin_user(request)
        raw = await file.read(2 * 1024 * 1024 + 1)
        if not raw or len(raw) > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Icon file must be under 2 MB.")
        ext: str | None = None
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = "png"
        elif raw.startswith(b"\xff\xd8\xff"):
            ext = "jpg"
        elif raw.startswith((b"GIF87a", b"GIF89a")):
            ext = "gif"
        elif len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            ext = "webp"
        if not ext:
            raise HTTPException(status_code=400, detail="Use a PNG, JPEG, WebP, or GIF icon.")
        blob_uri, _, _ = svc.cas.put_bytes(raw, ext=ext)
        return {"icon_url": f"/{blob_uri.lstrip('/')}"}

    router.include_router(verify_router)
    return router


def cbor_attestation(raw: bytes) -> bytes:
    from deltarag.webauthn import cbor_decode

    decoded = cbor_decode(raw)
    if not isinstance(decoded, dict) or not isinstance(decoded.get("authData"), bytes):
        raise TypeError("Attestation object is invalid.")
    return decoded["authData"]


def hmac_rp(got: bytes, rp_id: str) -> bool:
    return hmac.compare_digest(got, rp_id_hash(rp_id))


async def maybe_send_verification(svc: DeltaRAGService, request: Request, user: dict[str, Any]) -> str | None:
    if user.get("email_verified", True):
        return None
    config = await load_identity(svc.storage)
    if not (config["smtp"]["enabled"] and config["smtp"]["require_verification"]):
        return None
    raw = await svc.rbac.issue_email_verification(user["user_id"])
    base = _origin(svc, request, config)
    subject, text, html = render_verification_email(
        username=user.get("username") or "there",
        verify_url=f"{base}/login?verify={quote(raw)}",
    )
    await send_email(config, to=user["email"], subject=subject, text=text, html=html)
    return raw


async def maybe_send_invite(
    svc: DeltaRAGService,
    request: Request,
    *,
    email: str,
    token: str,
    role: str,
    workspace: str,
    existing_user: bool = False,
) -> str:
    config = await load_identity(svc.storage)
    base = _origin(svc, request, config)
    path = "/people" if existing_user else "/login"
    invite_url = f"{base}{path}?invite={quote(token)}"
    if not config["smtp"]["enabled"] or not token:
        return invite_url
    subject, text, html = render_invite_email(
        workspace=workspace,
        role=role,
        invite_url=invite_url,
    )
    await send_email(config, to=email, subject=subject, text=text, html=html)
    return invite_url
