"""Defaults for running DeltaRAG's published image without Compose."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from deltarag.config import DeltaRAGConfig


def configure_container_startup(config: DeltaRAGConfig) -> None:
    if Path.cwd() != Path("/app") or not any(
        marker.exists() for marker in (Path("/.dockerenv"), Path("/run/.containerenv"))
    ):
        return

    # The Compose files provide their own listener and cookie settings.
    if not Path("deltarag.yaml").exists():
        if "DELTARAG_HOST" not in os.environ:
            config.server.host = "0.0.0.0"
        if "DELTARAG_PORT" not in os.environ:
            config.server.port = 8080
    if config.server.cookie_secure is None:
        config.server.cookie_secure = False

    if config.demo.enabled or config.server.resolved_bootstrap_token():
        return
    token_path = Path(config.storage.sqlite_path).with_name(".bootstrap-token")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    create_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        with os.fdopen(os.open(token_path, create_flags, 0o600), "w") as token_file:
            token_file.write(secrets.token_urlsafe(32) + "\n")
    except FileExistsError:
        pass
    os.environ[config.server.bootstrap_token_env] = token_path.read_text().strip()
