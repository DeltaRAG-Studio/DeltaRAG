from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from deltarag import __version__
from deltarag.config import DeltaRAGConfig, load_config
from deltarag.engine.chat_engine import ChatTurnInProgress
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.container_startup import configure_container_startup
from deltarag.interfaces.demo_dispatch import DemoSessionDispatch, sandbox_config
from deltarag.interfaces.deps import RequestAccess
from deltarag.interfaces.ingest_limit import IngestJsonLimit
from deltarag.interfaces.mcp_http_transport import McpHttpEndpoint
from deltarag.interfaces.oauth_terms import OAuthTermsMiddleware, create_terms_router
from deltarag.interfaces.request_tenant import RequestTenantMiddleware
from deltarag.interfaces.routers import (
    api_keys,
    auth,
    benchmark,
    blobs,
    chat,
    chat_stream,
    collections,
    connectors,
    documents,
    editor,
    external_mcp,
    git_http,
    identity,
    im,
    interop,
    mcp_config,
    oauth_cli,
    provider_keys,
    retrieval,
    scoped_settings,
    settings,
    shares,
    skills,
    system,
    system_actions,
    team,
    tools,
    usage,
    versions,
    workspace_sso,
)
from deltarag.models import ConcurrencyConflictError
from deltarag.retrieval_budget import QueryBudgetError, SearchBusyError


def resolve_studio_dist() -> Path | None:
    """Studio build next to the working directory, the repo, or the installed package."""
    package_root = Path(__file__).resolve().parents[1]
    repo_root = Path(__file__).resolve().parents[3]
    for candidate in (
        Path("frontend/dist"),
        repo_root / "frontend" / "dist",
        package_root / "studio",
    ):
        path = candidate.resolve()
        if (path / "index.html").is_file():
            return path
    return None


def create_app(
    service: DeltaRAGService | None = None, *, config: DeltaRAGConfig | None = None
) -> FastAPI:
    if service is not None:
        return _create_service_app(service)

    cfg = config if config is not None else load_config(apply_demo_lockdown=False)
    if not cfg.demo.enabled:
        return _create_service_app(DeltaRAGService(cfg))

    demo_service = DeltaRAGService(sandbox_config(cfg))
    production = cfg.model_copy(deep=True)
    production.demo.enabled = False
    sandbox = _create_service_app(demo_service)
    app = _create_service_app(DeltaRAGService(production), sandbox=sandbox, demo=demo_service)
    app.add_middleware(DemoSessionDispatch, sandbox=sandbox, access=RequestAccess(demo_service))
    return app


def _create_service_app(
    svc: DeltaRAGService, *, sandbox: FastAPI | None = None, demo: DeltaRAGService | None = None
) -> FastAPI:
    mcp_http = McpHttpEndpoint(svc)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await svc.start()
        try:
            async with mcp_http.app.router.lifespan_context(mcp_http.app):
                yield
        finally:
            await svc.stop()

    app = FastAPI(
        title="DeltaRAG API",
        version=__version__,
        description="LLM-Free Incremental Multimodal RAG Engine with Three-Partition Bi-Temporal Isolation",
        lifespan=lifespan,
    )
    app.state.service = svc

    @app.exception_handler(ChatTurnInProgress)
    async def chat_conflict(_request: Request, exc: ChatTurnInProgress):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(QueryBudgetError)
    async def invalid_search_query(_request: Request, exc: QueryBudgetError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(SearchBusyError)
    async def search_busy(_request: Request, exc: SearchBusyError):
        return JSONResponse({"detail": str(exc)}, status_code=429, headers={"Retry-After": "1"})

    @app.exception_handler(ConcurrencyConflictError)
    async def ingest_conflict(_request: Request, _exc: ConcurrencyConflictError):
        return JSONResponse(
            {"detail": "The document changed during ingestion. Retry the request."},
            status_code=409, headers={"Retry-After": "1"},
        )

    app.router.routes.append(Route("/mcp", mcp_http))
    app.router.routes.append(Route("/mcp/", mcp_http, include_in_schema=False))
    app.add_middleware(RequestTenantMiddleware)
    app.add_middleware(IngestJsonLimit)
    access = RequestAccess(svc)
    app.add_middleware(OAuthTermsMiddleware, access=access)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=svc.cfg.server.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(create_terms_router(access))
    app.include_router(system.create_router(svc, access))
    app.include_router(auth.create_router(svc, access, demo=demo))
    app.include_router(workspace_sso.create_router(svc, access))
    app.include_router(identity.create_router(svc, access))
    app.include_router(im.create_router(svc, access))
    app.include_router(team.create_router(svc, access))
    app.include_router(settings.create_router(svc, access, demo=demo))
    app.include_router(provider_keys.create_router(svc, access))
    app.include_router(external_mcp.create_router(svc, access))
    app.include_router(skills.create_router(svc, access))
    app.include_router(scoped_settings.create_router(svc, access))
    app.include_router(connectors.create_router(svc, access))
    app.include_router(system_actions.create_router(svc, access))
    app.include_router(mcp_config.create_router(svc, access))
    app.include_router(chat.create_router(svc, access))
    app.include_router(chat_stream.create_router(svc, access))
    app.include_router(shares.create_router(svc, access))
    collection_paths = [Depends(access.resolve_collection_path)]
    app.include_router(collections.create_router(svc, access), dependencies=collection_paths)
    app.include_router(documents.create_router(svc, access), dependencies=collection_paths)
    app.include_router(git_http.create_router(svc, access), dependencies=collection_paths)
    app.include_router(editor.create_router(svc, access))
    app.include_router(api_keys.create_router(svc, access))
    app.include_router(oauth_cli.create_router(svc, access))
    app.include_router(benchmark.create_router(svc, access))
    app.include_router(interop.create_router(svc, access))
    app.include_router(usage.create_router(svc, access))
    app.include_router(tools.create_router(svc, access))
    app.include_router(versions.create_router(svc, access), dependencies=collection_paths)
    app.include_router(retrieval.create_router(svc, access), dependencies=collection_paths)
    app.include_router(blobs.create_router(svc, access))

    # --- Optional Built React+Vite SPA Fallback (Post-Routing 404 Handler) ---
    # Implemented as a 404 exception handler (NOT a catch-all GET route!) so API routes
    # always preserve exact 404 / 405 (Allow) / 307 trailing-slash semantics.

    dist_dir = resolve_studio_dist()
    if (
        svc.cfg.server.serve_frontend_dist
        and dist_dir is not None
        and (dist_dir / "index.html").is_file()
    ):
        _reserved_prefixes = ("api", "blobs", "docs", "git", "redoc", "openapi.json")

        @app.exception_handler(StarletteHTTPException)
        async def spa_http_exception_handler(request: Request, exc: StarletteHTTPException):
            if exc.status_code == 404 and request.method == "GET" and exc.detail == "Not Found":
                rel_path = request.url.path.lstrip("/")
                first_seg = rel_path.split("/", 1)[0]
                if first_seg not in _reserved_prefixes:
                    if rel_path:
                        candidate = (dist_dir / rel_path).resolve()
                        if candidate.is_file() and candidate.is_relative_to(dist_dir):
                            return FileResponse(candidate)
                        # Missing static asset (has file extension like .js/.css/.png) -> keep 404
                        if "." in Path(rel_path).name:
                            return JSONResponse(status_code=404, content={"detail": "Not Found"})
                    accept = request.headers.get("accept", "")
                    if "text/html" in accept or "*/*" in accept or not accept:
                        return FileResponse(
                            dist_dir / "index.html",
                            headers={"Cache-Control": "no-cache"},
                        )
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=exc.headers,
            )

    if sandbox is not None:
        production_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def combined_lifespan(root: FastAPI):
            async with sandbox.router.lifespan_context(sandbox), production_lifespan(root) as state:
                yield state

        app.router.lifespan_context = combined_lifespan
    return app


app = create_app()


def main() -> None:
    cfg = load_config(apply_demo_lockdown=False)
    configure_container_startup(cfg)
    uvicorn.run(
        create_app(config=cfg),
        host=cfg.server.host,
        port=cfg.server.port,
        reload=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
