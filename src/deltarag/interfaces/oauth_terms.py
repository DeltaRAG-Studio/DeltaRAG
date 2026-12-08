from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette._utils import get_route_path
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from deltarag.interfaces.deps import RequestAccess

TERMS_PATH = "/api/v1/auth/terms"
_ALLOWED = {
    ("GET", "/api/v1/auth/status"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", TERMS_PATH),
}


class AcceptTerms(BaseModel):
    accept_terms: Literal[True]
    terms_version: str = Field(min_length=1, max_length=40)


class OAuthTermsMiddleware:
    def __init__(self, app: ASGIApp, access: RequestAccess) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = get_route_path(scope).rstrip("/")
            if path.startswith(("/api/", "/blobs/")) and (scope["method"], path) not in _ALLOWED:
                request = Request(scope)
                token = self.access.extract_session_token(request)
                if token and (version := await self.access.service.rbac.pending_oauth_terms(token)):
                    response = JSONResponse(
                        {"detail": {"code": "terms_required", "terms_version": version}},
                        status_code=403,
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def create_terms_router(access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.post(TERMS_PATH)
    async def accept_terms(body: AcceptTerms, request: Request) -> dict[str, bool]:
        token = access.extract_session_token(request)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        try:
            await access.service.rbac.accept_oauth_terms(token, body.terms_version)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    return router
