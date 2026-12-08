"""Collection routes for connector imports. The worker starts after the service."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from deltarag.connectors.access import admit_import, shared_collection
from deltarag.connectors.importing.authz import (
    account_blocked,
    can_manage_watch,
    session_can_read,
    tenant_blocked,
)
from deltarag.connectors.importing.configured import resolve_connector
from deltarag.connectors.importing.ids import safe_remote_id
from deltarag.connectors.importing.jobs import create_import
from deltarag.connectors.importing.runner import ConnectorImportRunner
from deltarag.connectors.importing.schemas import (
    ImportCreateRequest,
    ImportJobList,
    ImportJobResponse,
    WatchActionRequest,
    WatchList,
    WatchResponse,
    job_response,
    watch_response,
)
from deltarag.connectors.importing.store import (
    get_record,
    job_key,
    load_index,
    remove_index,
    update_watch,
    watch_key,
)
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.storage.tenant_context import tenant_scope

_ACK = (
    "Knowledge base readers can access the imported snapshot. "
    "Set acknowledge_reader_access to true to continue."
)


def create_router(svc: DeltaRAGService, access: RequestAccess) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_app: Any):
        runner = ConnectorImportRunner(svc)
        _app.state.connector_import_runner = runner
        await runner.start()
        try:
            yield
        finally:
            await runner.stop()
            _app.state.connector_import_runner = None

    router = APIRouter(lifespan=lifespan)

    async def session_caller(request: Request, name: str, permission: str) -> tuple[dict[str, Any], Any]:
        await access.assert_collection_access(request, name, required_permission=permission)
        status = await svc.rbac.get_status(access.extract_session_token(request))
        user = status.get("current_user")
        tenant = status.get("active_tenant") or {}
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        if tenant_blocked(tenant):
            raise HTTPException(status_code=403, detail="This workspace is closed.")
        if account_blocked(user):
            raise HTTPException(status_code=403, detail="This account cannot import documents.")
        with tenant_scope(str(tenant["tenant_id"])):
            collection = await svc.storage.get_collection(name)
        if collection is None:
            raise HTTPException(status_code=404, detail="Knowledge base not found.")
        return user, collection

    async def import_caller(request: Request, name: str) -> tuple[dict[str, Any], Any]:
        user, collection = await session_caller(request, name, "docs:write")
        return {"tenant_id": collection.tenant_id, "user_id": user["user_id"], "user": user}, collection

    def selections(body: ImportCreateRequest) -> list[dict[str, str]]:
        chosen: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in body.selections:
            remote_id = safe_remote_id(item.remote_id)
            if remote_id is None or remote_id in seen:
                if remote_id is None:
                    raise HTTPException(status_code=400, detail="Remote ids must be opaque provider identifiers.")
                continue
            seen.add(remote_id)
            chosen.append({"remote_id": remote_id, "kind": item.kind})
        return chosen

    @router.post(
        "/api/v1/collections/{name}/connector-imports",
        status_code=202, response_model=ImportJobResponse,
    )
    async def create_connector_import(
        name: str, body: ImportCreateRequest, request: Request,
    ) -> ImportJobResponse:
        reject_in_demo_mode(svc, "Connector import")
        if not body.acknowledge_reader_access:
            raise HTTPException(status_code=400, detail=_ACK)
        caller, collection = await import_caller(request, name)
        connector = await resolve_connector(
            svc, caller["user"], caller["tenant_id"], body.resource_id, body.scope_type or "",
        )
        if connector is None or connector.tenant_id != caller["tenant_id"]:
            raise HTTPException(status_code=404, detail="Connector resource not found.")
        if not session_can_read(caller["user"], connector):
            raise HTTPException(status_code=403, detail="You do not have permission to import from this connector.")
        if connector.scope_type == "personal":
            try:
                admit_import(
                    scope_type="personal",
                    shared_collection=await shared_collection(svc, collection, caller["user_id"]),
                    admin_ack=caller["user"]["effective_role"] == "admin",
                )
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
        job = await create_import(
            svc, caller, collection, connector, selections(body),
            watch=body.watch, interval=body.poll_interval_seconds,
        )
        runner = getattr(request.app.state, "connector_import_runner", None)
        if runner is not None:
            runner.notify()
        return job_response(job, collection.name)

    @router.get("/api/v1/collections/{name}/connector-imports", response_model=ImportJobList)
    async def list_connector_imports(name: str, request: Request) -> ImportJobList:
        _user, collection = await session_caller(request, name, "docs:read")
        index = await load_index(svc.storage)
        jobs = []
        for job_id in reversed(index["jobs"]):
            job = await get_record(svc.storage, job_key(job_id))
            if job and job.get("collection_id") == collection.collection_id:
                jobs.append(job_response(job, collection.name))
            if len(jobs) >= 50:
                break
        return ImportJobList(jobs=jobs)

    @router.get(
        "/api/v1/collections/{name}/connector-imports/watchers", response_model=WatchList,
    )
    async def list_watchers(name: str, request: Request) -> WatchList:
        _user, collection = await session_caller(request, name, "docs:read")
        index = await load_index(svc.storage)
        watchers = []
        for watch_id in index["watches"]:
            watch = await get_record(svc.storage, watch_key(watch_id))
            if watch and not watch.get("removed") and watch.get("collection_id") == collection.collection_id:
                watchers.append(watch_response(watch))
        return WatchList(watchers=watchers)

    async def managed_watch(name: str, watch_id: str, request: Request) -> dict[str, Any]:
        user, collection = await session_caller(request, name, "docs:read")
        watch = await get_record(svc.storage, watch_key(watch_id))
        if watch is None or watch.get("removed") or watch.get("collection_id") != collection.collection_id:
            raise HTTPException(status_code=404, detail="Watcher not found.")
        if not can_manage_watch(user, watch, await resolve_connector(
            svc, user, collection.tenant_id, watch["resource_id"], watch.get("scope_type", ""),
        )):
            raise HTTPException(status_code=403, detail="You cannot change this watcher.")
        return watch

    @router.post(
        "/api/v1/collections/{name}/connector-imports/watchers/{watch_id}",
        response_model=WatchResponse,
    )
    async def change_watcher(
        name: str, watch_id: str, body: WatchActionRequest, request: Request,
    ) -> WatchResponse:
        await managed_watch(name, watch_id, request)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            if body.action == "pause":
                current["status"] = "paused"
                return current
            current["status"] = "active"
            current["retry"] = 0
            current["last_error"] = ""
            current["next_poll_at"] = datetime.now(UTC).isoformat()
            return current

        saved = await update_watch(svc.storage, watch_id, mutate)
        if saved is None:
            raise HTTPException(status_code=404, detail="Watcher not found.")
        runner = getattr(request.app.state, "connector_import_runner", None)
        if runner is not None:
            runner.notify()
        return watch_response(saved)

    @router.delete("/api/v1/collections/{name}/connector-imports/watchers/{watch_id}")
    async def delete_watcher(name: str, watch_id: str, request: Request) -> dict[str, str]:
        await managed_watch(name, watch_id, request)

        def mutate(current: dict[str, Any]) -> dict[str, Any]:
            current["removed"] = True
            current["status"] = "removed"
            return current

        await update_watch(svc.storage, watch_id, mutate)
        await remove_index(svc.storage, "watches", watch_id)
        return {"deleted": watch_id}

    @router.get(
        "/api/v1/collections/{name}/connector-imports/{job_id}", response_model=ImportJobResponse,
    )
    async def get_connector_import(name: str, job_id: str, request: Request) -> ImportJobResponse:
        _user, collection = await session_caller(request, name, "docs:read")
        job = await get_record(svc.storage, job_key(job_id))
        if job is None or job.get("collection_id") != collection.collection_id:
            raise HTTPException(status_code=404, detail="Import job not found.")
        return job_response(job, collection.name)

    return router
