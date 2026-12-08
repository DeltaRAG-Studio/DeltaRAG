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
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.identity import (
    WEBAUTHN_CHALLENGE_KEY,
    apply_identity_update,
    authorize_url,
    exchange_oauth,
    load_identity,
    provider_ready,
    public_identity,
    public_providers,
    read_state,
    render_invite_email,
    render_reset_email,
    render_verification_email,
    save_identity,
    send_email,
    sign_state,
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


async def _update_challenge(
    svc: DeltaRAGService, challenge: str, replacement: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    for _ in range(8):
        row = await svc.storage.get_setting(WEBAUTHN_CHALLENGE_KEY)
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
            current[challenge] = payload = replacement
        if await svc.storage.compare_and_put_setting(WEBAUTHN_CHALLENGE_KEY, current, version):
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
        current = await load_identity(svc.storage)
        updated = apply_identity_update(current, req.model_dump())
        await save_identity(svc.storage, updated)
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
        provider: str,
        request: Request,
        mode: str = "login",
        terms: bool = False,
        terms_version: str = "",
    ) -> RedirectResponse:
        reject_in_demo_mode(svc, "OAuth sign-in")
        if not svc.cfg.server.is_loopback_bound() and not (
            await svc.rbac.get_status(access.extract_session_token(request))
        )["initialized"]:
            raise HTTPException(status_code=401, detail="Create the first administrator before using OAuth.")
        config = await load_identity(svc.storage)
        if not config.get("state_secret"):
            config = apply_identity_update(config, {})
            await save_identity(svc.storage, config)
        try:
            item = provider_ready(config, provider)
        except ValueError as exc:
            target = "/settings/profile" if mode == "bind" else "/login"
            return RedirectResponse(url=f"{target}?oauth_error={quote(str(exc))}", status_code=302)
        bind_user = ""
        if mode == "bind":
            user = await svc.rbac.resolve_session(access.extract_session_token(request))
            if not user:
                return RedirectResponse(url="/login?oauth_error=Sign%20in%20before%20linking%20an%20account", status_code=302)
            bind_user = user["user_id"]
        base = _origin(svc, request, config)
        redirect_uri = f"{base}/api/v1/auth/oauth/{provider}/callback"
        extra: dict[str, str] = {}
        if mode != "bind":
            invite = (request.query_params.get("invite") or "").strip()
            join = (request.query_params.get("join") or "").strip()
            if invite:
                extra["invite"] = invite[:180]
            if join:
                extra["join"] = join[:180]
        state = sign_state(
            config["state_secret"],
            {
                "provider": provider,
                "mode": "bind" if mode == "bind" else "login",
                "terms": terms_version if terms else "",
                "uid": bind_user,
                "nonce": secrets.token_hex(8),
                "exp": (datetime.now(UTC) + timedelta(minutes=10)).timestamp(),
                **extra,
            },
        )
        return RedirectResponse(
            url=authorize_url(
                provider=provider,
                client_id=item["client_id"],
                redirect_uri=redirect_uri,
                state=state,
                authorize_endpoint=str(item.get("authorize_url") or ""),
                scopes=str(item.get("scopes") or ""),
            ),
            status_code=302,
        )

    @router.get("/api/v1/auth/oauth/{provider}/callback")
    async def oauth_callback(
        provider: str, request: Request, code: str = "", state: str = "", error: str = ""
    ) -> RedirectResponse:
        reject_in_demo_mode(svc, "OAuth sign-in")
        failure = "/login"
        if error or not code or not state:
            return RedirectResponse(
                url=f"{failure}?oauth_error={quote(error or 'The identity provider did not complete sign-in.')}",
                status_code=302,
            )
        config = await load_identity(svc.storage)
        try:
            payload = read_state(config.get("state_secret") or "", state)
            if payload.get("provider") != provider:
                raise ValueError("OAuth state does not match this provider.")
            item = provider_ready(config, provider)
            base = _origin(svc, request, config)
            profile = await exchange_oauth(
                provider=provider,
                client_id=item["client_id"],
                client_secret=item["client_secret"],
                code=code,
                redirect_uri=f"{base}/api/v1/auth/oauth/{provider}/callback",
                token_url=str(item.get("token_url") or ""),
                userinfo_url=str(item.get("userinfo_url") or ""),
            )
            _user, token = await svc.rbac.complete_oauth(
                provider=provider,
                subject=profile["subject"],
                email=profile["email"],
                username=profile["username"],
                avatar_url=profile.get("avatar_url") or "",
                bind_user_id=str(payload.get("uid") or "") or None,
                invite_token=str(payload.get("invite") or ""),
                join_token=str(payload.get("join") or ""),
                terms_version=str(payload.get("terms") or ""),
            )
        except Exception as exc:
            return RedirectResponse(url=f"/login?oauth_error={quote(str(exc))}", status_code=302)
        destination = "/settings/profile?linked=" + provider if payload.get("mode") == "bind" else "/overview"
        response = RedirectResponse(url=destination, status_code=302)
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
        challenge = b64url_encode(secrets.token_bytes(32))
        await _update_challenge(
            svc,
            challenge,
            {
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
        challenge = b64url_encode(secrets.token_bytes(32))
        await _update_challenge(
            svc,
            challenge,
            {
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
