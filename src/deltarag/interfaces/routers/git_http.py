"""Git smart HTTP remote for one knowledge base.

Username is ignored when a password is present. The password is an API key:
``docs:read`` can clone and pull, and ``ingest:write`` can also push. A browser
session cookie is never accepted, so opening the URL does not silently clone
the library.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import zlib
from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from starlette.requests import Request as StarletteRequest

from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.git_ingest import (
    MAX_GIT_FILE_BYTES,
    ensure_repo,
    materialize_text,
    read_sync,
    repo_lock,
    repo_path,
    sync_repository,
)
from deltarag.interfaces.deps import RequestAccess

logger = logging.getLogger(__name__)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/collections/{name}/git")
    async def git_status(name: str, request: Request) -> dict:
        await access.assert_collection_access(request, name, required_permission="docs:read")
        if svc.cfg.demo.enabled:
            return {"enabled": False, "remote_url": "", "branch": "main", "last_sync": None}
        owner = await access.get_collection_owner_tid(name)
        path = repo_path(svc.cfg, owner, name)
        state = read_sync(path) or {}
        last = state.get("last_sync") if isinstance(state.get("last_sync"), dict) else None
        return {
            "enabled": True,
            "remote_url": _remote_url(request, name),
            "branch": "main",
            "last_sync": last,
        }

    @router.api_route("/git/{collection}.git", methods=["GET", "POST"])
    @router.api_route("/git/{collection}.git/{git_path:path}", methods=["GET", "POST"])
    async def git_remote(collection: str, request: Request, git_path: str = "") -> Response:
        reject_in_demo_mode(svc, "Using a Git remote")
        token = _basic_token(request.headers.get("authorization"))
        if not token:
            return _unauthorized()
        writing = _is_write(request, git_path)
        try:
            actor = await _authorize(access, request, token, collection, writing)
        except HTTPException as exc:
            if exc.status_code == 401:
                return _unauthorized()
            raise
        tenant = str(actor["tenant_id"])
        try:
            path = repo_path(svc.cfg, tenant, collection)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Knowledge base not found.") from exc
        lock = repo_lock(tenant, collection)
        await asyncio.to_thread(lock.acquire)
        try:
            await asyncio.to_thread(ensure_repo, path)
            if not writing:
                await materialize_text(svc, collection, path)
            body = await _bounded_body(request)
            status, headers, payload = await asyncio.to_thread(
                _call_git, path, collection, request.method, git_path, request.url.query, body,
                request.headers.get("content-type", ""),
            )
            if writing and status.startswith("200"):
                try:
                    report = await sync_repository(svc, collection, path)
                except Exception:
                    logger.exception("Git push was stored but ingest failed for %s", collection)
                    return _ingest_incomplete()
                if report.get("errors"):
                    logger.error("Git ingest left errors for %s: %s", collection, report["errors"][:5])
                    return _ingest_incomplete()
            code = int(status.split(" ", 1)[0])
            return Response(content=payload, status_code=code, headers=headers)
        finally:
            lock.release()

    return router


def _remote_url(request: Request, collection: str) -> str:
    return f"{str(request.base_url).rstrip('/')}/git/{quote(collection, safe='')}.git"


def _ingest_incomplete() -> Response:
    return Response(
        "The Git push was stored, but ingest did not finish.",
        status_code=500,
        media_type="text/plain",
    )


def _unauthorized() -> Response:
    return Response(
        "Authentication required.",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="DeltaRAG"'},
        media_type="text/plain",
    )


def _basic_token(header: str | None) -> str | None:
    if not header or not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header.split(" ", 1)[1].strip(), validate=False)
        user, _, password = decoded.decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return None
    token = password.strip() or user.strip()
    return token or None


def _is_write(request: Request, git_path: str) -> bool:
    service = request.query_params.get("service", "")
    if service == "git-receive-pack":
        return True
    return request.method == "POST" and git_path.rstrip("/").endswith("git-receive-pack")


async def _authorize(
    access: RequestAccess,
    request: Request,
    token: str,
    collection: str,
    writing: bool,
) -> dict:
    scoped = _bearer_request(request, token)
    if writing:
        return await access.authorize_programmatic(
            scoped, scope="ingest:write", collection=collection,
        )
    try:
        return await access.authorize_programmatic(
            scoped, scope="docs:read", collection=collection,
        )
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        return await access.authorize_programmatic(
            scoped, scope="ingest:write", collection=collection,
        )


def _bearer_request(request: Request, token: str) -> Request:
    headers = [
        (key, value)
        for key, value in request.scope["headers"]
        if key.lower() not in {b"cookie", b"authorization"}
    ]
    headers.append((b"authorization", f"Bearer {token}".encode()))
    return StarletteRequest({**request.scope, "headers": headers}, request.receive)


async def _bounded_body(request: Request) -> bytes:
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_GIT_FILE_BYTES:
            raise HTTPException(status_code=413, detail="Git request is larger than 100 MiB.")
        chunks.append(chunk)
    body = b"".join(chunks)
    if request.headers.get("content-encoding", "").lower() != "gzip":
        return body
    return _gunzip(body)


def _gunzip(payload: bytes) -> bytes:
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    try:
        for start in range(0, len(payload), 64 * 1024):
            out.extend(decompressor.decompress(payload[start:start + 64 * 1024], MAX_GIT_FILE_BYTES + 1))
            if len(out) > MAX_GIT_FILE_BYTES:
                break
        out.extend(decompressor.flush(MAX_GIT_FILE_BYTES + 1))
    except zlib.error as exc:
        raise HTTPException(status_code=400, detail="Git request gzip is invalid.") from exc
    if len(out) > MAX_GIT_FILE_BYTES:
        raise HTTPException(status_code=413, detail="Git request is larger than 100 MiB.")
    return bytes(out)


def _call_git(
    path,
    collection: str,
    method: str,
    git_path: str,
    query: str,
    body: bytes,
    content_type: str,
) -> tuple[str, dict[str, str], bytes]:
    from dulwich.errors import GitProtocolError, NotGitRepository
    from dulwich.repo import Repo
    from dulwich.server import DictBackend
    from dulwich.web import HTTPGitApplication

    try:
        with Repo(str(path)) as repo:
            application = HTTPGitApplication(DictBackend({f"/{collection}.git": repo}))
            return _run_git_application(application, collection, method, git_path, query, body, content_type)
    except NotGitRepository as exc:
        raise HTTPException(status_code=404, detail="Git repository not found.") from exc
    except GitProtocolError as exc:
        raise HTTPException(status_code=400, detail="Invalid Git request.") from exc
    except Exception as exc:
        logger.error("Git HTTP backend failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Git service unavailable.") from exc


def _run_git_application(
    application, collection: str, method: str, git_path: str, query: str, body: bytes, content_type: str,
) -> tuple[str, dict[str, str], bytes]:
    suffix = f"/{git_path.lstrip('/')}" if git_path else ""
    status_holder: dict[str, str] = {"status": "500 Internal Server Error"}
    header_holder: list[tuple[str, str]] = []
    written: list[bytes] = []

    def start_response(status: str, headers: list[tuple[str, str]], exc_info=None):
        status_holder["status"] = status
        header_holder[:] = list(headers)

        def write(data: bytes) -> None:
            if data:
                written.append(data)

        return write

    environ = {
        "REQUEST_METHOD": method,
        "SCRIPT_NAME": "",
        "PATH_INFO": f"/{collection}.git{suffix}",
        "QUERY_STRING": query,
        "SERVER_NAME": "deltarag",
        "SERVER_PORT": "80",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": BytesIO(body),
        "wsgi.errors": BytesIO(),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
        "CONTENT_TYPE": content_type,
        "CONTENT_LENGTH": str(len(body)),
    }
    result = application(environ, start_response)
    try:
        yielded = list(result)
    finally:
        close = getattr(result, "close", None)
        if close is not None:
            close()
    kept = {
        key: value
        for key, value in header_holder
        if key.lower() not in {"transfer-encoding", "connection", "content-length"}
    }
    return status_holder["status"], kept, b"".join([*written, *yielded])
