from __future__ import annotations

import asyncio
import secrets
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from deltarag.access_moderation import AccessBlocked
from deltarag.auth import SESSION_COOKIE_NAME
from deltarag.engine.demo_mode import (
    client_ip_from_request,
    demo_status_payload,
    enforce_demo_rate_limit,
    reject_in_demo_mode,
)
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.login_limiter import LoginRateLimiter
from deltarag.interfaces.requests import (
    ChangePasswordRequest,
    LoginRequest,
    MergedLoginRequest,
    RegisterRequest,
    SwitchTenantRequest,
    UpdateProfileRequest,
)
from deltarag.storage.tenant_context import system_rls_bypass, tenant_scope


class AccessStatusBody(BaseModel):
    status: str = Field(pattern="^(active|disabled|banned)$")
    reason: str = Field(default="", max_length=280)


class AppealContactBody(BaseModel):
    user_id: str | None = None


def create_router(
    svc: DeltaRAGService, access: RequestAccess, *, demo: DeltaRAGService | None = None
) -> APIRouter:
    router = APIRouter()
    login_limiter = LoginRateLimiter()

    async def password_login(req: LoginRequest | MergedLoginRequest, request: Request) -> tuple[dict[str, Any], str]:
        peer = client_ip_from_request(request, svc.cfg.server.trusted_proxy_ips)
        async with login_limiter.account_lock(req.email):
            login_limiter.check(peer, req.email)
            try:
                result = await svc.rbac.login(email=req.email, password=req.password, remember_me=req.remember_me)
            except ValueError:
                login_limiter.fail(peer, req.email)
                raise
            login_limiter.reset(peer, req.email)
            return result

    async def registration_requires_verification() -> bool:
        from deltarag.identity import load_identity

        config = await load_identity(svc.storage)
        return bool(config["smtp"]["enabled"] and config["smtp"]["require_verification"])

    async def unverified_signup(request: Request, user: dict[str, Any]) -> dict[str, Any]:
        from deltarag.interfaces.routers.identity import maybe_send_verification

        try:
            await maybe_send_verification(svc, request, user)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Account was created but the verification email could not be sent.",
            ) from exc
        return {"user": user, "token": "", "verification_required": True}

    @router.get("/api/v1/auth/status")
    async def auth_status(request: Request) -> dict[str, Any]:
        status = await svc.rbac.get_status(access.extract_session_token(request))
        status["demo_mode"] = bool(status["session_is_demo"])
        status["demo"] = demo_status_payload(demo or svc)
        status["login_prism_stage"] = bool(svc.cfg.lab.login_prism_stage)
        return status

    @router.post("/api/v1/auth/demo-login")
    async def auth_demo_login(request: Request, response: Response) -> dict[str, Any]:
        if not svc.cfg.demo.enabled:
            raise HTTPException(status_code=404, detail="Online demo mode is not enabled.")
        enforce_demo_rate_limit(
            svc,
            request,
            bucket="demo_login",
            limit=min(30, svc.cfg.demo.rate_limit_rpm),
            window_seconds=60,
        )
        try:
            user, token = await svc.rbac.issue_demo_session(svc.cfg.demo.viewer_email)
        except AccessBlocked as exc:
            raise HTTPException(status_code=403, detail=exc.payload) from exc
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=24 * 3600,
        )
        return {"user": user, "token": token, "demo_mode": True}

    @router.post("/api/v1/auth/register")
    async def auth_register(
        req: RegisterRequest, response: Response, request: Request
    ) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Account registration")
        status = await svc.rbac.get_status(access.extract_session_token(request))
        if not status["initialized"] and not svc.cfg.server.is_loopback_bound():
            # Creating the first administrator on a network-bound instance requires the
            # one-time bootstrap token. Without it, whoever reaches the port first would
            # otherwise be granted admin. The token is accepted only while no user exists.
            expected = svc.cfg.server.resolved_bootstrap_token()
            supplied = request.headers.get("X-DeltaRAG-Bootstrap-Token", "").strip()
            if not expected:
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "First-run registration is disabled while the server is bound to a "
                        "network interface. Set DELTARAG_BOOTSTRAP_TOKEN and supply it via the "
                        "X-DeltaRAG-Bootstrap-Token header, or initialize on loopback."
                    ),
                )
            if not supplied or not secrets.compare_digest(supplied, expected):
                raise HTTPException(
                    status_code=401,
                    detail="A valid X-DeltaRAG-Bootstrap-Token header is required.",
                )
        try:
            user, token = await svc.rbac.register(
                email=req.email,
                username=req.username,
                password=req.password,
                tenant_name=req.tenant_name,
                email_verified=False,
                allow_unverified_login=not await registration_requires_verification(),
                invite_token=req.invite_token,
                join_token=req.join_token,
                terms_version=req.terms_version if req.accept_terms else "",
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not token:
            return await unverified_signup(request, user)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=svc.cfg.auth.session_ttl_hours * 3600,
        )
        return {"user": user, "token": token}

    @router.post("/api/v1/auth/session")
    @router.post("/api/v1/auth/login-or-register")
    async def auth_login_or_register(
        req: MergedLoginRequest, response: Response, request: Request
    ) -> dict[str, Any]:
        """Sign in, or create the account on first use once the terms are accepted."""
        reject_in_demo_mode(svc, "Account registration")
        try:
            user, token = await password_login(req, request)
            created = False
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            if not req.accept_terms or not req.terms_version.strip():
                raise HTTPException(
                    status_code=401,
                    detail=(
                        "This email has no account yet, or the password does not match. "
                        "Accept the Terms and Privacy Policy to create an account."
                    ),
                ) from exc
            status = await svc.rbac.get_status(access.extract_session_token(request))
            if not status["initialized"] and not svc.cfg.server.is_loopback_bound():
                expected = svc.cfg.server.resolved_bootstrap_token()
                supplied = request.headers.get("X-DeltaRAG-Bootstrap-Token", "").strip()
                if not expected or not supplied or not secrets.compare_digest(supplied, expected):
                    raise HTTPException(
                        status_code=401,
                        detail=(
                            "First-run registration requires DELTARAG_BOOTSTRAP_TOKEN "
                            "and the X-DeltaRAG-Bootstrap-Token header."
                        ),
                    ) from exc
            username = req.username.strip() or req.email.split("@", 1)[0]
            try:
                user, token = await svc.rbac.register(
                    email=req.email,
                    username=username,
                    password=req.password,
                    tenant_name=req.tenant_name,
                    email_verified=False,
                    allow_unverified_login=not await registration_requires_verification(),
                    invite_token=req.invite_token,
                    join_token=req.join_token,
                    terms_version=req.terms_version,
                )
            except PermissionError as reg_exc:
                raise HTTPException(status_code=403, detail=str(reg_exc)) from reg_exc
            except ValueError as reg_exc:
                # Never reveal whether the email exists: an existing account with a
                # different password is reported as a plain credential failure.
                detail = (
                    "Invalid email or password."
                    if "already exists" in str(reg_exc)
                    else str(reg_exc)
                )
                raise HTTPException(status_code=401, detail=detail) from reg_exc
            created = True
            if not token:
                return {**await unverified_signup(request, user), "created": True}
        ttl = svc.cfg.auth.session_ttl_hours
        max_age = (ttl if req.remember_me else min(ttl, 24)) * 3600
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=max_age,
        )
        return {"user": user, "token": token, "created": created}

    @router.post("/api/v1/auth/login")
    async def auth_login(req: LoginRequest, response: Response, request: Request) -> dict[str, Any]:
        try:
            user, token = await password_login(req, request)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        max_age = (svc.cfg.auth.session_ttl_hours if req.remember_me else 24) * 3600
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
            max_age=max_age,
        )
        return {"user": user, "token": token}

    @router.post("/api/v1/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        await svc.rbac.logout(access.extract_session_token(request))
        # A browser only overwrites a cookie when name, domain and path match. The session
        # cookie is issued with `secure` on non-loopback deployments, so the deletion must
        # carry the same attributes or the cookie survives a logout over HTTPS.
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            httponly=True,
            samesite="lax",
            secure=svc.cfg.server.resolved_cookie_secure(),
        )
        return {"ok": True}

    @router.post("/api/v1/auth/switch-tenant")
    async def auth_switch_tenant(req: SwitchTenantRequest, request: Request) -> dict[str, Any]:
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            tenant = await svc.rbac.switch_tenant(token, req.tenant_id)
            return {"active_tenant": tenant}
        except AccessBlocked as exc:
            raise HTTPException(status_code=403, detail=exc.payload) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/v1/auth/moderation/users/{user_id}")
    async def moderate_user(user_id: str, body: AccessStatusBody, request: Request) -> dict[str, Any]:
        actor = await access.require_admin_user(request)
        if actor is None:
            raise HTTPException(status_code=401, detail="Platform admin authentication required.")
        try:
            user = await svc.rbac.set_user_access(
                actor_user_id=actor["user_id"],
                user_id=user_id,
                status=body.status,
                reason=body.reason,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"user": user}

    @router.post("/api/v1/auth/moderation/workspaces/{tenant_id}")
    async def moderate_workspace(
        tenant_id: str, body: AccessStatusBody, request: Request
    ) -> dict[str, Any]:
        actor = await access.require_admin_user(request)
        if actor is None:
            raise HTTPException(status_code=401, detail="Platform admin authentication required.")
        try:
            tenant = await svc.rbac.set_workspace_access(
                actor_user_id=actor["user_id"],
                tenant_id=tenant_id,
                status=body.status,
                reason=body.reason,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"tenant": tenant}

    @router.put("/api/v1/auth/moderation/appeal-contact")
    async def set_appeal_contact(body: AppealContactBody, request: Request) -> dict[str, Any]:
        actor = await access.require_admin_user(request)
        if actor is None:
            raise HTTPException(status_code=401, detail="Platform admin authentication required.")
        try:
            return await svc.rbac.set_appeal_contact(
                actor_user_id=actor["user_id"],
                user_id=(body.user_id or "").strip() or None,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.patch("/api/v1/auth/profile")
    async def auth_update_profile(req: UpdateProfileRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Profile editing")
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            user = await svc.rbac.update_profile(
                token,
                username=req.username,
                bio=req.bio,
                title=req.title,
                avatar_color=req.avatar_color,
                avatar_url=req.avatar_url,
                profile_visibility=req.profile_visibility,
                people_enabled=req.people_enabled,
            )
            return {"user": user}
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/auth/profile/avatar")
    async def auth_upload_avatar(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Avatar upload")
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        current_user = await svc.rbac.resolve_session(token)
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required.")

        max_bytes = 2 * 1024 * 1024
        raw = await file.read(max_bytes + 1)
        if not raw or len(raw) > max_bytes:
            raise HTTPException(status_code=400, detail="Avatar file must be under 2 MB.")

        # Sniff actual image magic bytes instead of trusting client MIME/extension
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
            raise HTTPException(
                status_code=400,
                detail="Only valid PNG, JPEG, WebP, or GIF image files are supported.",
            )

        blob_uri, _, _ = await asyncio.to_thread(svc.cas.put_bytes, raw, ext=ext)
        public_url = f"/{blob_uri.lstrip('/')}"
        with system_rls_bypass("Replace an authenticated user's previous avatar ACL"):
            await svc.storage.delete_blob_acls_for_resource("avatar", current_user["user_id"])
        with tenant_scope(current_user["tenant_id"]):
            await svc.storage.add_blob_acl(
                blob_uri=blob_uri,
                resource_kind="avatar",
                resource_id=current_user["user_id"],
                tenant_id=current_user["tenant_id"],
                owner_user_id=current_user["user_id"],
            )
        try:
            user = await svc.rbac.update_profile(
                token, avatar_url=public_url, trusted_avatar_upload=True
            )
            return {"user": user, "avatar_url": public_url}
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/v1/auth/change-password")
    async def auth_change_password(req: ChangePasswordRequest, request: Request) -> dict[str, Any]:
        reject_in_demo_mode(svc, "Password changes")
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            return await svc.rbac.change_password(
                token,
                current_password=req.current_password,
                new_password=req.new_password,
                revoke_other_sessions=req.revoke_other_sessions,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
