from __future__ import annotations

from pathlib import Path

from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from deltarag.auth import DEMO_SESSION_PREFIX
from deltarag.config import DeltaRAGConfig, ParserConfig, StorageConfig
from deltarag.interfaces.deps import RequestAccess

AUTH_PREFIX = "/api/v1/auth/"


def sandbox_config(config: DeltaRAGConfig) -> DeltaRAGConfig:
    production_db = Path(config.storage.sqlite_path).resolve()
    production_cas = Path(config.storage.cas_dir).resolve()
    root = Path(config.demo.sandbox_dir or production_db.parent / "demo-sandbox").resolve()
    if (
        production_db.is_relative_to(root)
        or production_cas.is_relative_to(root)
        or root.is_relative_to(production_cas)
        or any((root / name).is_symlink() for name in ("deltarag.db", "blobs", ".master.key"))
    ):
        raise ValueError("The demo sandbox directory must use storage separate from production.")
    sandbox = config.model_copy(deep=True)
    sandbox.storage = StorageConfig(sqlite_path=str(root / "deltarag.db"), cas_dir=str(root / "blobs"))
    sandbox.parser = ParserConfig()
    sandbox.server.admin_token_env = ""
    sandbox.server.bootstrap_token_env = ""
    return sandbox


class DemoSessionDispatch:
    """Send demo credentials to a separate app before any production route runs."""

    def __init__(self, app: ASGIApp, *, sandbox: ASGIApp, access: RequestAccess) -> None:
        self.app = app
        self.sandbox = sandbox
        self.access = access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            request = Request(scope)
            path = scope["path"].rstrip("/")
            root = scope.get("root_path", "")
            if root and path.startswith(f"{root}/"):
                path = path[len(root):]
            token = self.access.extract_session_token(request) or ""
            if path == f"{AUTH_PREFIX}demo-login" or (
                token.startswith(DEMO_SESSION_PREFIX) and await self._use_sandbox(path, token)
            ):
                await self.sandbox(scope, receive, send)
                return
        await self.app(scope, receive, send)

    async def _use_sandbox(self, path: str, token: str) -> bool:
        if not path.startswith(AUTH_PREFIX) or path == f"{AUTH_PREFIX}logout":
            return True
        # An expired or reset demo cookie must not hide production login and registration.
        status = await self.access.service.rbac.get_status(token)
        return bool(status["current_user"] and status["session_is_demo"])
