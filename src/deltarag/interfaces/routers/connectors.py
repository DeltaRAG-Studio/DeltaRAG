from __future__ import annotations

from typing import Any, TypeVar

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ValidationError

from deltarag.connectors.access import guard_import_target, importable_connectors, open_scope
from deltarag.connectors.capabilities import provider_catalog
from deltarag.connectors.errors import ProviderFailure
from deltarag.connectors.http import open_client
from deltarag.connectors.inputs import BrowseInput, ConnectorInput, ConnectorPatch, DownloadInput
from deltarag.connectors.registry import browse_item, download_item
from deltarag.connectors.store import ConnectorStore, public_connector, seal_fields
from deltarag.engine.demo_mode import reject_in_demo_mode
from deltarag.engine.resource_scopes import ScopeConflict, VersionMismatch
from deltarag.engine.scoped_skills import ScopeType
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.routers.skills import parse_skill_version

_ERRORS = {
    "auth": (502, "The provider rejected the connector credentials."),
    "provider": (502, "The provider request failed."),
    "redirect": (502, "The provider download host was rejected."),
    "validation": (400, "The connector request was rejected."),
    "missing": (404, "The external item is unavailable."),
    "too_large": (413, "The external item exceeds the connector size limit."),
}


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, ProviderFailure):
        status, detail = _ERRORS[exc.kind]
        return HTTPException(status_code=status, detail=detail)
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail="Connector not found.")
    if isinstance(exc, VersionMismatch):
        return HTTPException(status_code=412, detail="This connector changed. Reload and retry.")
    if isinstance(exc, ScopeConflict):
        return HTTPException(
            status_code=409, detail="Connector settings changed. Reload and retry."
        )
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail="Connector configuration is invalid.")
    raise exc


_ModelT = TypeVar("_ModelT", bound=BaseModel)


async def _parse(request: Request, model: type[_ModelT]) -> _ModelT:
    try:
        payload = await request.json()
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Connector configuration is invalid.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Connector configuration is invalid.")
    try:
        return model.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=400, detail="Connector configuration is invalid.") from None


def create_router(service: DeltaRAGService, access: RequestAccess) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/connectors/providers")
    async def connector_providers(request: Request) -> dict[str, Any]:
        _rbac, _tenant, _active, user = await access.resolve_tenant_context(
            request,
            required_permission="docs:read",
        )
        if user is None:
            raise HTTPException(status_code=401, detail="Authentication required.")
        return provider_catalog()

    @router.get("/api/v1/workspaces/{workspace_id}/connectors/importable")
    async def importable(request: Request, workspace_id: str) -> list[dict[str, Any]]:
        return await importable_connectors(service, access, request, workspace_id)

    def mount(prefix: str, scope_type: ScopeType) -> None:
        async def list_connectors(
            request: Request, workspace_id: str | None = None
        ) -> list[dict[str, Any]]:
            scope, _tenant, _user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=False,
            )
            return [public_connector(item) for item in await ConnectorStore(service, scope).list()]

        async def create_connector(
            request: Request, workspace_id: str | None = None
        ) -> dict[str, Any]:
            reject_in_demo_mode(service, "Connector configuration")
            body = await _parse(request, ConnectorInput)
            if body.admin_publish_ack is not None:
                raise HTTPException(
                    status_code=400,
                    detail="Publish acknowledgement is not accepted on connector configuration.",
                )
            scope, _tenant, _user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=True,
            )
            try:
                created = body
                if scope.type != "platform" and created.credential_env:
                    raise ValueError("Environment credentials require platform scope.")
                fields = seal_fields(
                    service,
                    name=created.name,
                    provider=created.provider,
                    enabled=created.enabled,
                    config=created.config,
                    credentials=created.credentials,
                    credential_env=created.credential_env,
                    clear=created.clear_credentials,
                    current=None,
                )
                return public_connector(await ConnectorStore(service, scope).write(fields))
            except (ProviderFailure, ValueError, ScopeConflict) as exc:
                raise _http(exc) from None

        async def update_connector(
            connector_id: str,
            request: Request,
            workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> dict[str, Any]:
            reject_in_demo_mode(service, "Connector configuration")
            body = await _parse(request, ConnectorPatch)
            if body.admin_publish_ack is not None:
                raise HTTPException(
                    status_code=400,
                    detail="Publish acknowledgement is not accepted on connector configuration.",
                )
            version = parse_skill_version(if_match, legacy=False)
            scope, _tenant, _user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=True,
            )
            store = ConnectorStore(service, scope)
            try:
                current = next(
                    (item for item in await store.list() if item["id"] == connector_id), None
                )
                if current is None:
                    raise KeyError(connector_id)
                if scope.type != "platform" and body.credential_env:
                    raise ValueError("Environment credentials require platform scope.")
                fields = seal_fields(
                    service,
                    name=body.name if body.name is not None else current["name"],
                    provider=current["provider"],
                    enabled=current["enabled"] if body.enabled is None else body.enabled,
                    config=body.config if body.config is not None else current["config"],
                    credentials=body.credentials,
                    credential_env=body.credential_env
                    if body.credential_env is not None
                    else current.get("credential_env"),
                    clear=body.clear_credentials,
                    current=current,
                )
                return public_connector(
                    await store.write(fields, resource_id=connector_id, version=version)
                )
            except (ProviderFailure, KeyError, VersionMismatch, ScopeConflict, ValueError) as exc:
                raise _http(exc) from None

        async def delete_connector(
            connector_id: str,
            request: Request,
            workspace_id: str | None = None,
            if_match: str | None = Header(default=None),
        ) -> dict[str, Any]:
            reject_in_demo_mode(service, "Connector configuration")
            version = parse_skill_version(if_match, legacy=False)
            scope, _tenant, _user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=True,
            )
            try:
                return public_connector(
                    await ConnectorStore(service, scope).write(
                        None,
                        resource_id=connector_id,
                        version=version,
                    )
                )
            except (KeyError, VersionMismatch, ScopeConflict) as exc:
                raise _http(exc) from None

        async def _saved(scope: Any, connector_id: str) -> dict[str, Any]:
            current = next(
                (
                    item
                    for item in await ConnectorStore(service, scope).list()
                    if item["id"] == connector_id
                ),
                None,
            )
            if current is None:
                raise KeyError(connector_id)
            return current

        async def browse_connector(
            connector_id: str,
            request: Request,
            workspace_id: str | None = None,
        ) -> dict[str, Any]:
            reject_in_demo_mode(service, "Connector browse")
            body = await _parse(request, BrowseInput)
            scope, tenant, user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=False,
                browse=True,
            )
            try:
                await guard_import_target(service, access, scope, tenant, user, body.collection)
                async with open_client() as client:
                    return await browse_item(
                        service, await _saved(scope, connector_id), body.cursor, client,
                        parent_id=body.parent_id,
                    )
            except HTTPException:
                raise
            except (ProviderFailure, KeyError, httpx.HTTPError, ValueError) as exc:
                raise _http(
                    exc if not isinstance(exc, httpx.HTTPError) else ProviderFailure("provider")
                ) from None

        async def download_connector(
            connector_id: str,
            request: Request,
            workspace_id: str | None = None,
        ) -> dict[str, Any]:
            reject_in_demo_mode(service, "Connector download")
            body = await _parse(request, DownloadInput)
            scope, tenant, user = await open_scope(
                service,
                access,
                request,
                scope_type,
                workspace_id,
                write=False,
                browse=True,
            )
            try:
                await guard_import_target(service, access, scope, tenant, user, body.collection)
                async with open_client() as client:
                    return await download_item(
                        service, await _saved(scope, connector_id), body.item_id, client
                    )
            except HTTPException:
                raise
            except (ProviderFailure, KeyError, httpx.HTTPError, ValueError) as exc:
                raise _http(
                    exc if not isinstance(exc, httpx.HTTPError) else ProviderFailure("provider")
                ) from None

        names = {
            list_connectors: f"list_{scope_type}_connectors",
            create_connector: f"create_{scope_type}_connector",
            update_connector: f"update_{scope_type}_connector",
            delete_connector: f"delete_{scope_type}_connector",
            browse_connector: f"browse_{scope_type}_connector",
            download_connector: f"download_{scope_type}_connector",
        }
        routes = [
            ("GET", prefix, list_connectors),
            ("POST", prefix, create_connector),
            ("PATCH", prefix + "/{connector_id}", update_connector),
            ("DELETE", prefix + "/{connector_id}", delete_connector),
            ("POST", prefix + "/{connector_id}/browse", browse_connector),
            ("POST", prefix + "/{connector_id}/download", download_connector),
        ]
        for method, path, endpoint in routes:
            endpoint.__name__ = names[endpoint]
            router.add_api_route(path, endpoint, methods=[method])

    mount("/api/v1/platform/connectors", "platform")
    mount("/api/v1/workspaces/{workspace_id}/connectors", "workspace")
    mount("/api/v1/me/workspaces/{workspace_id}/connectors", "personal")
    return router
